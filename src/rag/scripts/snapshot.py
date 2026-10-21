"""Create/verify a dated, reproducible local ChromaDB snapshot.

Run from src/rag:
    uv run python scripts/snapshot.py create --date 2026-10-20
    uv run python scripts/snapshot.py verify --date 2026-10-20

No index rebuilding or automatic git commits. The snapshot is *local* until
its binary data is published to the team's DVC or another shared data store.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sqlite3
import tempfile
import subprocess
import sys
from datetime import date, datetime, timezone
from pathlib import Path

RAG_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = RAG_ROOT.parents[1]
sys.path.insert(0, str(RAG_ROOT))

COLLECTION_NAME = "fomo_docs"
CHUNK_SIZE = 1200
OVERLAP = 150


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for piece in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(piece)
    return h.hexdigest()


def tree_files(root: Path) -> dict[str, str]:
    if not root.is_dir():
        raise RuntimeError(f"Missing vector database directory: {root}")
    files = {
        p.relative_to(root).as_posix(): sha256_file(p)
        for p in sorted(root.rglob("*")) if p.is_file()
    }
    if "chroma.sqlite3" not in files:
        raise RuntimeError("Snapshot is missing chroma.sqlite3")
    return files


def tree_sha256(files: dict[str, str]) -> str:
    # Stable fingerprint, independent of file enumeration order.
    h = hashlib.sha256()
    for name, checksum in sorted(files.items()):
        h.update(f"{name}\t{checksum}\n".encode("utf-8"))
    return h.hexdigest()


def get_code_commit() -> str:
    return subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=REPO_ROOT, text=True
    ).strip()


def inspect_index(db_dir: Path, docs_path: Path) -> dict:
    """Verify indexed chunk IDs exactly match the frozen input & chunk config."""
    import chromadb
    from rag.chunker import chunk_document
    from rag.loader import load_jsonl

    sqlite_path = db_dir / "chroma.sqlite3"
    if not sqlite_path.exists():
        raise RuntimeError(f"Chroma SQLite file not found: {sqlite_path}")
    with sqlite3.connect(f"file:{sqlite_path}?mode=ro", uri=True) as con:
        integrity = con.execute("PRAGMA integrity_check").fetchone()[0]
    if integrity != "ok":
        raise RuntimeError(f"SQLite integrity check failed: {integrity}")

    # Important: ChromaDB may write its local SQLite/HNSW files simply when opened.
    # Always inspect a disposable working copy, never mutate the frozen snapshot.
    with tempfile.TemporaryDirectory(prefix="fomo_snapshot_inspect_") as temp:
        working_db = Path(temp) / "vector_db"
        shutil.copytree(db_dir, working_db)
        client = chromadb.PersistentClient(path=str(working_db.resolve()))
        # get_collection (not get_or_create_collection) fails if collection is absent.
        collection = client.get_collection(name=COLLECTION_NAME)
        actual_ids = set(collection.get(include=[])["ids"])
        collection_count = collection.count()
        if len(actual_ids) != collection_count:
            raise RuntimeError("Duplicate or inconsistent chunk IDs in ChromaDB")
        sample = collection.get(limit=1, include=["embeddings"])
        vectors = sample.get("embeddings")
        dims = len(vectors[0]) if vectors is not None and len(vectors) else None
        collection_metadata = collection.metadata
        del collection, client

    documents = load_jsonl(str(docs_path))
    expected_ids = set()
    fingerprint = hashlib.sha256()
    for doc in sorted(documents, key=lambda d: str(d["doc_id"])):
        fingerprint.update(f"{doc['doc_id']}:{doc['content_hash']}\n".encode("utf-8"))
        chunks = chunk_document(doc, chunk_size=CHUNK_SIZE, overlap=OVERLAP)
        for i, _ in enumerate(chunks):
            expected_ids.add(f"{doc['doc_id']}::{doc['content_hash'][:12]}::{i}")

    missing = expected_ids - actual_ids
    extra = actual_ids - expected_ids
    if missing or extra:
        raise RuntimeError(
            "Snapshot index is NOT an exact match to the frozen docs.jsonl + "
            f"chunk settings. Missing chunks: {len(missing)}; extra/stale chunks: "
            f"{len(extra)}. Do not label it reproducible until resolved."
        )

    if dims != 384:
        raise RuntimeError(f"Unexpected embedding dimension: {dims!r} (expected 384)")

    return {
        "documents_active": len(documents),
        "indexed_chunks": collection_count,
        "embedding_dimensions_verified": dims,
        "collection_name": COLLECTION_NAME,
        "cosine_distance_config": collection_metadata,
        "corpus_content_version_recomputed": fingerprint.hexdigest()[:16],
        "sqlite_integrity": integrity,
        "index_matches_input": True,
    }


def create_snapshot(day: str) -> None:
    folder = RAG_ROOT / "snapshots" / day
    db_source = RAG_ROOT / "vector_db"
    docs_source = REPO_ROOT / "data" / "docs.jsonl"
    folder.mkdir(parents=True, exist_ok=True)
    db_copy = folder / "vector_db"
    docs_copy = folder / "docs.jsonl"
    manifest_path = folder / "manifest.json"
    # Git should keep the small manifest but never commit the ~38MB database.
    (folder / ".gitignore").write_text("vector_db/\ndocs.jsonl\n", encoding="utf-8")

    if not docs_source.is_file():
        raise RuntimeError(f"Input file not found: {docs_source}")
    if manifest_path.exists():
        print("Snapshot already has a manifest; verifying rather than rewriting it.")
        verify_snapshot(day)
        return
    if not db_copy.exists():
        if not db_source.is_dir():
            raise RuntimeError(f"Local vector database not found: {db_source}")
        shutil.copytree(db_source, db_copy)
        print("Copied ChromaDB into dated snapshot directory.")
    else:
        print("Using the existing dated ChromaDB copy; not overwriting it.")
    if not docs_copy.exists():
        shutil.copy2(docs_source, docs_copy)
        print("Copied exact input docs.jsonl into snapshot directory.")

    # Do not silently label an older input copy as if it were the current file.
    docs_hash = sha256_file(docs_copy)
    if docs_hash != sha256_file(docs_source):
        raise RuntimeError(
            "Snapshot's docs.jsonl and current input differ. Keep the old "
            "snapshot, choose another date/name or recover the matching input."
        )

    stats = inspect_index(db_copy, docs_copy)
    files = tree_files(db_copy)
    manifest = {
        "schema_version": 1,
        "snapshot_date": day[:10],
        "snapshot_id": day,
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "status": "locally_verified_not_uploaded",
        "git_commit_at_snapshot": get_code_commit(),
        "input": {
            "repo_relative_path": "data/docs.jsonl",
            "stored_copy": "docs.jsonl",
            "sha256": docs_hash,
            "bytes": docs_copy.stat().st_size,
        },
        "index": {
            "directory": "vector_db",
            "sha256_manifest_digest": tree_sha256(files),
            "file_sha256": files,
            **stats,
        },
        "settings": {
            "chunk_size_characters": CHUNK_SIZE,
            "chunk_overlap_characters": OVERLAP,
            "embedding": "ChromaDB DefaultEmbeddingFunction (all-MiniLM-L6-v2)",
            "top_k_demo": 3,
        },
        "runtime": {
            "local_env": f"FOMO_CHROMA_PATH=src/rag/snapshots/{day}/vector_db",
            "docker_env": "FOMO_CHROMA_PATH=/app/vector_db",
            "docker_mount_example": f"<host snapshot>/vector_db:/app/vector_db:ro",
        },
        "distribution": "Local only. Publish full snapshot via the team's DVC remote or shared storage before claiming team-wide reproducibility.",
    }
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"CREATED & VERIFIED: {manifest_path}")
    print(f"documents={stats['documents_active']} indexed_chunks={stats['indexed_chunks']} dims={stats['embedding_dimensions_verified']}")
    print(f"input sha256={docs_hash}")
    print("NOTE: This is locally verified. The 38MB database needs DVC/shared storage for other teammates.")


def verify_snapshot(day: str) -> None:
    folder = RAG_ROOT / "snapshots" / day
    manifest_path = folder / "manifest.json"
    if not manifest_path.is_file():
        raise RuntimeError(f"No snapshot manifest: {manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    db_dir = folder / "vector_db"
    frozen_docs = folder / "docs.jsonl"
    actual_hash = sha256_file(frozen_docs)
    if actual_hash != manifest["input"]["sha256"]:
        raise RuntimeError("Frozen docs.jsonl checksum mismatch")
    actual_files = tree_files(db_dir)
    if actual_files != manifest["index"]["file_sha256"]:
        raise RuntimeError("ChromaDB file checksums differ from recorded snapshot")
    if tree_sha256(actual_files) != manifest["index"]["sha256_manifest_digest"]:
        raise RuntimeError("ChromaDB tree fingerprint mismatch")
    stats = inspect_index(db_dir, frozen_docs)
    for k in ("documents_active", "indexed_chunks", "embedding_dimensions_verified", "corpus_content_version_recomputed"):
        if stats[k] != manifest["index"][k]:
            raise RuntimeError(f"Snapshot metadata mismatch in {k}")
    print(f"VERIFIED snapshot {day}: {stats['documents_active']} documents, {stats['indexed_chunks']} chunks, {stats['embedding_dimensions_verified']} dims")
    print("Input SHA-256, Chroma file hashes, SQLite integrity and input-to-index chunk IDs all match.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=["create", "verify"])
    parser.add_argument("--date", default="2026-10-20", help="Snapshot label YYYY-MM-DD")
    args = parser.parse_args()
    # A version suffix preserves earlier snapshots instead of rewriting them.
    # E.g., 2026-10-20-v2 is a new immutable snapshot under the same date.
    snapshot_date, sep, revision = args.date.partition("-v")
    date.fromisoformat(snapshot_date)
    if sep and (not revision.isdigit() or int(revision) < 2):
        parser.error("snapshot revision must be -v2, -v3, ...")
    if args.date != snapshot_date and not sep:
        parser.error("invalid snapshot label")
    if args.operation == "create":
        create_snapshot(args.date)
    else:
        verify_snapshot(args.date)


if __name__ == "__main__":
    main()
