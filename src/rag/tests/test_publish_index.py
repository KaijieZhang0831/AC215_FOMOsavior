"""publish_index: the unattended run that builds the index from the corpus and uploads it."""
import gzip
import json
import shutil
import tarfile
from datetime import datetime, timezone
from pathlib import Path

import pytest

from rag.fetch_index import fetch_index
from rag.publish_index import archive_name, check_store, publish_index
from rag.retrieve import retrieve

NOW = datetime(2026, 11, 21, 15, 4, 5, tzinfo=timezone.utc)
CORPUS = "gs://bucket/serving/abc/docs.jsonl.gz"
DEST = "gs://bucket/rag"


class Bucket:
    """A stand-in for GCS: downloads copy a local file, uploads are kept in a folder."""

    def __init__(self, corpus_file: Path, folder: Path):
        self.corpus_file, self.folder, self.uploaded = corpus_file, folder, []
        folder.mkdir()

    def download(self, uri: str, dest: Path) -> None:
        assert uri == CORPUS
        shutil.copyfile(self.corpus_file, dest)

    def upload(self, src: Path, uri: str) -> None:
        self.uploaded.append(uri)
        shutil.copyfile(src, self.folder / uri.rsplit("/", 1)[1])


@pytest.fixture
def bucket(docs_file, tmp_path):
    packed = tmp_path / "docs.jsonl.gz"
    packed.write_bytes(gzip.compress(docs_file.read_bytes()))
    return Bucket(packed, tmp_path / "bucket")


def run(bucket, tmp_path, **kwargs):
    return publish_index(CORPUS, DEST, work=tmp_path / "work", download=bucket.download, upload=bucket.upload,
                         now=NOW, **kwargs)


def test_archive_names_sort_by_time():
    assert archive_name(NOW) == "vector_db_20261121T150405Z.tar.gz"
    assert archive_name(NOW) > "vector_db_2026-10-21T0233Z.tar.gz"      # newer than the archive published in October


def test_the_archive_and_then_its_manifest_are_uploaded(store, bucket, tmp_path):
    manifest = run(bucket, tmp_path)
    name = "vector_db_20261121T150405Z.tar.gz"
    assert bucket.uploaded == [f"{DEST}/{name}", f"{DEST}/{name}.manifest.json"]     # the manifest marks a finished run
    assert json.loads((bucket.folder / f"{name}.manifest.json").read_text()) == manifest


def test_the_manifest_describes_the_index(store, bucket, tmp_path, monkeypatch):
    monkeypatch.setenv("FOMO_CODE_VERSION", "abc1234")
    manifest = run(bucket, tmp_path)
    assert manifest["documents"] == {"hn_story": 1, "readme": 2, "release_note": 1}      # the superseded README is left out
    assert manifest["chunks"] > 4 and manifest["latest_releases"] is None
    assert (manifest["chunk_size"], manifest["overlap"], manifest["collection"]) == (1200, 150, "fomo_docs")
    assert manifest["corpus"] == CORPUS and manifest["code_version"] == "abc1234"
    assert manifest["created_at"] == "2026-11-21T15:04:05Z"
    archive = bucket.folder / "vector_db_20261121T150405Z.tar.gz"
    assert manifest["archive_bytes"] == archive.stat().st_size and len(manifest["archive_sha256"]) == 64


def test_the_published_archive_is_what_the_service_loads(store, bucket, tmp_path, monkeypatch):
    manifest = run(bucket, tmp_path)
    archive = bucket.folder / "vector_db_20261121T150405Z.tar.gz"
    with tarfile.open(archive) as tar:
        assert "vector_db/chroma.sqlite3" in tar.getnames()
    target = tmp_path / "service" / "vector_db"
    fetch_index(manifest["archive"], target, download=lambda uri, dest: shutil.copyfile(archive, dest))
    monkeypatch.setenv("FOMO_CHROMA_PATH", str(target))
    results = retrieve("Which cloud models can Ollama run?", top_k=1)
    assert results[0]["doc_id"] == "gh_release:2"


def test_the_scope_is_applied_and_recorded(store, bucket, tmp_path):
    manifest = run(bucket, tmp_path, latest_releases=0)
    assert manifest["latest_releases"] == 0 and "release_note" not in manifest["documents"]


def test_a_local_corpus_path_needs_no_download(store, docs_file, tmp_path):
    uploaded = []
    manifest = publish_index(str(docs_file), DEST, work=tmp_path / "work", now=NOW,
                             download=lambda *a: pytest.fail("no download expected"),
                             upload=lambda src, uri: uploaded.append(uri))
    assert manifest["corpus"] == str(docs_file) and len(uploaded) == 2


def test_nothing_is_uploaded_when_the_check_fails(store, bucket, tmp_path, monkeypatch):
    monkeypatch.setattr("rag.publish_index.check_store", lambda chunks: (_ for _ in ()).throw(RuntimeError("index check failed")))
    with pytest.raises(RuntimeError, match="index check failed"):
        run(bucket, tmp_path)
    assert bucket.uploaded == []


def test_check_store_rejects_a_store_that_lost_chunks(indexed):
    assert check_store(indexed) == indexed
    with pytest.raises(RuntimeError, match="chunks written"):
        check_store(indexed + 1)


def test_check_store_rejects_an_empty_store(store):
    with pytest.raises(RuntimeError, match="0 in the store"):
        check_store(0)
