"""Build the vector index from the published corpus and publish it, in one unattended run.

    python -m rag publish-index --corpus gs://<bucket>/serving/<version>/docs.jsonl.gz \\
                                --dest gs://<bucket>/rag --latest-releases 10

This is what the Cloud Run job fomo-rag-index runs (scripts/deploy_rag.sh index-job). Embedding the corpus
takes hours on CPU, so it does not belong in a terminal session. The run

  1. downloads the corpus file (a local path works too)
  2. indexes the documents in scope (scope.py) into a fresh Chroma store in the work folder
  3. checks the store: it holds exactly the chunks that were written, and a query returns results
  4. packs it as vector_db_<UTC time>.tar.gz, the layout fetch_index.py expects
  5. uploads the archive, then a manifest next to it (same name, .manifest.json)

The manifest is written last, so an archive without a manifest is a run that did not finish. Every run gets
its own timestamped name and nothing is overwritten: `deploy_rag.sh deploy` picks the newest archive, and an
older one stays available for a rollback (INDEX_URI=...).
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import tarfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from rag.loader import load_jsonl
from rag.scope import select_documents, summary

log = logging.getLogger("rag.publish_index")

Download = Callable[[str, Path], None]   # (gs:// URI, local file to write)
Upload = Callable[[Path, str], None]     # (local file, gs:// URI)
CHUNK_SIZE, OVERLAP = 1200, 150          # the settings of every index so far (index.build_index defaults)


def _split(uri: str) -> tuple[str, str]:
    bucket, _, name = uri.removeprefix("gs://").partition("/")
    return bucket, name


def gcs_download(uri: str, dest: Path) -> None:
    from google.cloud import storage

    bucket, name = _split(uri)
    storage.Client(project=os.environ.get("GCP_PROJECT") or None).bucket(bucket).blob(name).download_to_filename(str(dest))


def gcs_upload(src: Path, uri: str) -> None:
    from google.cloud import storage

    bucket, name = _split(uri)
    blob = storage.Client(project=os.environ.get("GCP_PROJECT") or None).bucket(bucket).blob(name)
    blob.upload_from_filename(str(src), if_generation_match=0)   # refuse to replace an existing object


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def archive_name(now: datetime) -> str:
    return f"vector_db_{now.astimezone(timezone.utc):%Y%m%dT%H%M%SZ}.tar.gz"


def check_store(expected_chunks: int) -> int:
    """The store must hold what was written and answer a query; returns the chunk count."""
    from rag.store import get_collection

    collection = get_collection()
    count = collection.count()
    if count != expected_chunks or count == 0:
        raise RuntimeError(f"index check failed: {expected_chunks} chunks written, {count} in the store")
    found = collection.query(query_texts=["what does this project do"], n_results=1)["ids"][0]
    if not found:
        raise RuntimeError("index check failed: a query returned no result")
    return count


def publish_index(corpus: str, dest: str, latest_releases: int | None = None, work: Path | str = "/tmp/rag-index",
                  download: Download | None = None, upload: Upload | None = None,
                  now: datetime | None = None) -> dict:
    """Build, check, pack and upload the index; returns the manifest that was published."""
    from rag.index import build_index
    from rag.store import COLLECTION_NAME, EMBEDDING_MODEL

    download, upload = download or gcs_download, upload or gcs_upload
    now = now or datetime.now(timezone.utc)
    started = time.monotonic()
    work = Path(work)
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)

    if corpus.startswith("gs://"):
        corpus_file = work / Path(_split(corpus)[1]).name
        download(corpus, corpus_file)
    else:
        corpus_file = Path(corpus)
    in_scope = select_documents(load_jsonl(str(corpus_file)), latest_releases)
    documents = summary(in_scope)
    log.info("corpus %s: %d documents in scope %s", corpus, len(in_scope), documents)

    store = work / "vector_db"
    os.environ["FOMO_CHROMA_PATH"] = str(store)   # store.get_collection reads it on every call
    chunks = build_index(input_path=str(corpus_file), chunk_size=CHUNK_SIZE, overlap=OVERLAP,
                         latest_releases=latest_releases)
    check_store(chunks)

    name = archive_name(now)
    archive = work / name
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(store, arcname="vector_db")
    manifest = {
        "archive": f"{dest.rstrip('/')}/{name}",
        "archive_bytes": archive.stat().st_size,
        "archive_sha256": sha256(archive),
        "created_at": now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "corpus": corpus,
        "corpus_sha256": sha256(corpus_file),
        "latest_releases": latest_releases,
        "documents": documents,
        "chunks": chunks,
        "chunk_size": CHUNK_SIZE,
        "overlap": OVERLAP,
        "collection": COLLECTION_NAME,
        "embedding": EMBEDDING_MODEL,
        "code_version": os.environ.get("FOMO_CODE_VERSION") or None,
        "build_seconds": round(time.monotonic() - started),
    }
    manifest_file = work / (name + ".manifest.json")
    manifest_file.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    upload(archive, manifest["archive"])
    upload(manifest_file, manifest["archive"] + ".manifest.json")
    log.info("published %s (%d chunks, %d bytes)", manifest["archive"], chunks, manifest["archive_bytes"],
             extra={"fields": {"event": "publish_index", **manifest}})
    return manifest
