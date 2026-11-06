"""Evaluate Monica's 5 retrieval questions against the real Chroma index.

Run from src/rag after creating a snapshot:
    uv run python scripts/evaluate_monica_rag.py --snapshot 2026-10-20

This measures document/evidence Hit@3, NOT generated-answer accuracy.
"""
from __future__ import annotations

import argparse
import json
import shutil
import tempfile
import sys
from datetime import datetime, timezone
from pathlib import Path

RAG_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = RAG_ROOT.parents[1]
sys.path.insert(0, str(RAG_ROOT))


def norm(value: object) -> str:
    return str(value or "").casefold()


def evidence_match(metadata: dict, text: str, expected: dict) -> bool:
    for field in ("source", "repo_name", "doc_type"):
        if field in expected and norm(metadata.get(field)) != norm(expected[field]):
            return False
    if "title_contains" in expected and norm(expected["title_contains"]) not in norm(metadata.get("title")):
        return False
    return all(norm(term) in norm(text) for term in expected.get("text_contains_all", []))


def run(benchmark_path: Path, database_path: Path, output: Path, frozen_source: Path | None = None) -> int:
    import chromadb
    from rag.store import COLLECTION_NAME, get_embedding_function

    if not database_path.is_dir() or not (database_path / "chroma.sqlite3").is_file():
        raise RuntimeError(f"ChromaDB index missing: {database_path}")
    benchmark = json.loads(benchmark_path.read_text(encoding="utf-8"))
    questions = benchmark["questions"]
    if len(questions) < 5:
        raise RuntimeError("Expected at least five questions")
    client = chromadb.PersistentClient(path=str(database_path.resolve()))
    collection = client.get_collection(name=COLLECTION_NAME, embedding_function=get_embedding_function())
    reports = []
    hit_count = 0
    for item in questions:
        k = int(item.get("compare", {}).get("top_k", 3))
        result = collection.query(
            query_texts=[item["question"]],
            n_results=k,
            include=["documents", "metadatas", "distances"],
        )
        hits = []
        for rank, (chunk_id, text, meta, distance) in enumerate(
            zip(result["ids"][0], result["documents"][0], result["metadatas"][0], result["distances"][0]),
            start=1,
        ):
            matched = evidence_match(meta or {}, text or "", item["expected_evidence"])
            hits.append({
                "rank": rank, "chunk_id": chunk_id,
                "repo_name": (meta or {}).get("repo_name", ""),
                "doc_type": (meta or {}).get("doc_type", ""),
                "title": (meta or {}).get("title", ""),
                "section": (meta or {}).get("section", ""),
                "distance": float(distance),
                "matched_expected_evidence": matched,
            })
        success = any(hit["matched_expected_evidence"] for hit in hits)
        hit_count += int(success)
        reports.append({
            "id": item["id"], "question": item["question"],
            "expected_result": item["expected_result"], "hit_at_3": success, "top_results": hits,
        })
        print(f"{'PASS' if success else 'MISS'} {item['id']}: {item['question']}")
        for hit in hits:
            flag = '*' if hit['matched_expected_evidence'] else ' '
            print(f"  {flag}#{hit['rank']} {hit['repo_name']} | {hit['doc_type']} | {hit['title']} | {hit['section']}")
    record = {
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "benchmark_file": benchmark_path.relative_to(REPO_ROOT).as_posix(),
        "chroma_index_path": str(frozen_source or database_path),
        "collection_count": collection.count(),
        "metric": "Evidence Hit@3 (matching metadata and quoted evidence in a single retrieved chunk)",
        "note": "This does not evaluate LLM-generated answers or compare against a plain LLM.",
        "n_questions": len(questions), "hits": hit_count,
        "hit_at_3": hit_count / len(questions), "items": reports,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    print(f"EVIDENCE HIT@3: {hit_count}/{len(questions)} = {hit_count/len(questions):.1%}")
    print(f"Detailed results saved to {output}")
    if hit_count != len(questions):
        print("Some questions missed their gold evidence. Inspect results, do NOT claim 100% accuracy.")
    return 0  # Benchmark misses are results, not infrastructure crashes.


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--snapshot", default="2026-10-20")
    ap.add_argument("--benchmark", default=str(REPO_ROOT / "benchmark" / "questions" / "questions_monica_rag.json"))
    ap.add_argument("--db", default=None, help="Override path to a local Chroma index")
    args = ap.parse_args()
    database = Path(args.db) if args.db else RAG_ROOT / "snapshots" / args.snapshot / "vector_db"
    out = REPO_ROOT / "benchmark" / "results" / f"monica_rag_{args.snapshot}.json"
    database = database.resolve()
    # Check original checksums when this is a dated snapshot.
    manifest_path = database.parent / "manifest.json"
    if manifest_path.is_file():
        from snapshot import tree_files
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if tree_files(database) != manifest["index"]["file_sha256"]:
            raise RuntimeError(
                "Snapshot files changed since manifest was recorded. "
                "Do not benchmark this copy; create a new snapshot version."
            )
    # Querying ChromaDB may change underlying SQLite/HNSW files.
    # Run the benchmark on a disposable clone; keep the dated snapshot immutable.
    with tempfile.TemporaryDirectory(prefix="fomo_rag_eval_") as temporary:
        working_db = Path(temporary) / "vector_db"
        shutil.copytree(database, working_db)
        result = run(Path(args.benchmark).resolve(), working_db, out, frozen_source=database)
    sys.exit(result)


if __name__ == "__main__":
    main()
