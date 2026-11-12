"""fetch_index: the archive `rag serve` downloads on Cloud Run becomes a store it can query."""
import io
import shutil
import tarfile
from pathlib import Path

import pytest

from rag.fetch_index import fetch_index
from rag.retrieve import retrieve

URI = "gs://bucket/rag/vector_db_20261112T230000Z.tar.gz"


def pack(folder: Path, archive: Path, arcname: str) -> Path:
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(folder, arcname=arcname)
    return archive


def copy_from(archive: Path):
    """A stand-in for the bucket: "downloads" by copying a local file."""
    seen = []

    def download(uri: str, dest: Path) -> None:
        seen.append(uri)
        shutil.copyfile(archive, dest)

    download.seen = seen
    return download


@pytest.mark.parametrize("arcname", ["vector_db", "."], ids=["inside a folder", "at the top level"])
def test_a_published_index_is_unpacked_and_queryable(indexed, store, tmp_path, monkeypatch, arcname):
    archive = pack(store / "vector_db", tmp_path / "index.tar.gz", arcname)
    target = tmp_path / "cloudrun" / "vector_db"
    download = copy_from(archive)

    info = fetch_index(URI, target, download=download)

    assert download.seen == [URI]
    assert info["uri"] == URI and info["bytes"] == archive.stat().st_size and len(info["sha256"]) == 64
    assert (target / "chroma.sqlite3").is_file() and not target.with_name("vector_db.part").exists()
    monkeypatch.setenv("FOMO_CHROMA_PATH", str(target))            # the service opens what was fetched
    assert "clef:cloud" in retrieve("Which cloud models can Ollama run in v0.40.5?", top_k=1)[0]["text"]


def test_fetching_replaces_what_was_there(indexed, store, tmp_path):
    archive = pack(store / "vector_db", tmp_path / "index.tar.gz", "vector_db")
    target = tmp_path / "vector_db_target"
    (target / "old-collection").mkdir(parents=True)
    (target / "stale.txt").write_text("from an earlier index")

    fetch_index(URI, target, download=copy_from(archive))

    assert not (target / "stale.txt").exists() and not (target / "old-collection").exists()
    assert (target / "chroma.sqlite3").is_file()


def test_an_archive_without_a_store_is_refused_and_the_old_index_kept(tmp_path):
    notes = tmp_path / "notes"
    notes.mkdir()
    (notes / "readme.txt").write_text("not a vector store")
    archive = pack(notes, tmp_path / "wrong.tar.gz", "notes")
    target = tmp_path / "vector_db"
    target.mkdir()
    (target / "chroma.sqlite3").write_text("the index in use")

    with pytest.raises(ValueError, match="not an archive of a Chroma store"):
        fetch_index(URI, target, download=copy_from(archive))

    assert (target / "chroma.sqlite3").read_text() == "the index in use"
    assert not target.with_name("vector_db.part").exists()


def test_archive_members_cannot_escape_the_target(tmp_path):
    archive = tmp_path / "evil.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        payload = b"owned"
        member = tarfile.TarInfo("../../escaped.txt")
        member.size = len(payload)
        tar.addfile(member, io.BytesIO(payload))

    with pytest.raises(tarfile.FilterError):
        fetch_index(URI, tmp_path / "deep" / "vector_db", download=copy_from(archive))

    assert not list(tmp_path.rglob("escaped.txt"))
