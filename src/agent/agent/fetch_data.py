"""Download the corpus's latest published data before `agent serve` starts (used on Cloud Run).

On the VM and in Docker Compose the data comes from the mounted data/ folder. A Cloud Run
container has no such mount, so with FOMO_DATA_BUCKET set, `serve` first copies the newest
version from the bucket the serving VM already syncs from (scripts/bucket_sync.sh):

  FOMO_DATA_BUCKET=gs://fomosavior-dvc-508704/serving
    <prefix>/latest.json                       -> {"data_version": "...", "prefix": "gs://.../<version>"}
    <prefix>/<version>/fomo.duckdb             -> FOMO_DB_PATH        (metrics database for SQL)
    <prefix>/<version>/docs.jsonl.gz           -> FOMO_CORPUS_DIR/    (documents for retrieval)
    <prefix>/<version>/hot.json                -> FOMO_CORPUS_DIR/

Each file is written to a temporary name and renamed, so a half-downloaded file is never read.
Credentials: the Cloud Run service account through Application Default Credentials (it needs
read access to the bucket); no key file.
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Callable

log = logging.getLogger("agent.fetch_data")

Reader = Callable[[str], bytes]   # gs:// URI -> file content
FILES = ("fomo.duckdb", "docs.jsonl.gz", "hot.json")
OPTIONAL = ("hot.json",)   # for the corpus API; evaluation and the agent do not need it


def gcs_reader() -> Reader:
    from google.cloud import storage   # only needed when FOMO_DATA_BUCKET is set

    client = storage.Client(project=os.environ.get("GCP_PROJECT") or None)

    def read(uri: str) -> bytes:
        bucket, _, name = uri.removeprefix("gs://").partition("/")
        return client.bucket(bucket).blob(name).download_as_bytes()

    return read


def _write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".part")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def fetch(prefix: str, db_path: Path | str, corpus_dir: Path | str, read: Reader | None = None,
          version: str | None = None) -> str:
    """Copy the latest published version under `prefix` (or the given `version`, e.g. the frozen
    snapshot a benchmark was written on); returns its data version."""
    read = read or gcs_reader()
    prefix = prefix.rstrip("/")
    if version:
        src = f"{prefix}/{version}"
    else:
        latest = json.loads(read(f"{prefix}/latest.json"))
        version = latest["data_version"]
        src = (latest.get("prefix") or f"{prefix}/{version}").rstrip("/")
    targets = {"fomo.duckdb": Path(db_path), "docs.jsonl.gz": Path(corpus_dir) / "docs.jsonl.gz",
               "hot.json": Path(corpus_dir) / "hot.json"}
    for name in FILES:
        try:
            data = read(f"{src}/{name}")
        except Exception:
            if name not in OPTIONAL:
                raise
            log.warning("%s not published for data version %s; skipped (the agent does not read it)", name, version)
            continue
        _write(targets[name], data)
        log.info("fetched %s (%d bytes) for data version %s", name, len(data), version,
                 extra={"fields": {"event": "fetch_data", "file": name, "bytes": len(data), "data_version": version}})
    return version
