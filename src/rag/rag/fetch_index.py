"""Download the vector store before `rag serve` starts (used on Cloud Run).

In Docker Compose the store is the mounted data/vector_db folder. A Cloud Run container has no
such mount, so with FOMO_RAG_INDEX_URI set, `serve` first downloads one archive of the store
and unpacks it into FOMO_CHROMA_PATH:

  FOMO_RAG_INDEX_URI=gs://fomosavior-dvc-508704/rag/vector_db_20261112T230000Z.tar.gz
      a .tar.gz of the Chroma directory (chroma.sqlite3 plus one folder per collection), at the
      top level of the archive or inside one folder, as `scripts/deploy_rag.sh publish` packs it

The archive is unpacked into a temporary folder first and only moved into place when it holds
a Chroma store, so a broken download never replaces a working index. Credentials: the Cloud
Run service account through Application Default Credentials (it needs read access to the
bucket); no key file.
"""
from __future__ import annotations

import hashlib
import logging
import os
import shutil
import tarfile
from pathlib import Path
from typing import Callable

log = logging.getLogger("rag.fetch_index")

Download = Callable[[str, Path], None]   # (gs:// URI, local file to write)
STORE_FILE = "chroma.sqlite3"            # what every Chroma persistent directory contains


def gcs_download(uri: str, dest: Path) -> None:
    from google.cloud import storage   # only needed when FOMO_RAG_INDEX_URI is set

    bucket, _, name = uri.removeprefix("gs://").partition("/")
    client = storage.Client(project=os.environ.get("GCP_PROJECT") or None)
    client.bucket(bucket).blob(name).download_to_filename(str(dest))   # streamed to disk, not held in memory


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _store_root(folder: Path) -> Path | None:
    """The folder that holds chroma.sqlite3: `folder` itself or one directory below it."""
    if (folder / STORE_FILE).is_file():
        return folder
    for child in sorted(folder.iterdir()):
        if child.is_dir() and (child / STORE_FILE).is_file():
            return child
    return None


def fetch_index(uri: str, chroma_path: Path | str, download: Download | None = None) -> dict:
    """Unpack the archive at `uri` into `chroma_path`; returns what was fetched (uri, bytes, sha256)."""
    download = download or gcs_download
    target = Path(chroma_path)
    work = target.with_name(target.name + ".part")
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    try:
        archive = work / "index.tar.gz"
        download(uri, archive)
        size, sha = archive.stat().st_size, _sha256(archive)
        unpacked = work / "unpacked"
        with tarfile.open(archive, "r:gz") as tar:
            # "data" refuses absolute paths, links and anything that would land outside `unpacked`
            tar.extractall(unpacked, filter="data")
        root = _store_root(unpacked)
        if root is None:
            raise ValueError(f"{uri} holds no {STORE_FILE}: not an archive of a Chroma store")
        # the target may be a mounted folder, so empty it and move the files in rather than replace it
        target.mkdir(parents=True, exist_ok=True)
        for old in target.iterdir():
            shutil.rmtree(old) if old.is_dir() else old.unlink()
        for item in root.iterdir():
            shutil.move(str(item), str(target / item.name))
    finally:
        shutil.rmtree(work, ignore_errors=True)
    info = {"uri": uri, "bytes": size, "sha256": sha}
    log.info("fetched index %s (%d bytes) into %s", uri, size, target,
             extra={"fields": {"event": "fetch_index", **info}})
    return info
