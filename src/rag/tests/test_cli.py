"""python -m rag: each subcommand drives the right step; `serve` hands uvicorn a ready app (uvicorn.run stubbed)."""
import argparse
import logging
import shutil
import sys
import tarfile
from contextlib import contextmanager

from chromadb.api.models.Collection import Collection
from fastapi.testclient import TestClient

from rag.__main__ import main, serve

URI = "gs://bucket/rag/vector_db_20261112T230000Z.tar.gz"


@contextmanager
def restored_root_logger():
    """serve() calls logs.setup(), which replaces the root handlers; put pytest's back afterwards."""
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    try:
        yield
    finally:
        root.handlers[:] = handlers
        root.setLevel(level)


def fake_uvicorn_run(monkeypatch):
    """Record what serve() would start instead of listening on a port."""
    calls = []
    monkeypatch.setattr("uvicorn.run", lambda app, **kwargs: calls.append((app, kwargs)))
    return calls


def test_index_command_indexes_the_corpus(store, docs_file, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["rag", "index", "--input", str(docs_file)])
    main()

    from rag.store import get_collection

    assert capsys.readouterr().out.strip() == f"Indexed {get_collection().count()} chunks."


def test_query_command_prints_the_retrieved_context(indexed, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["rag", "query", "Which cloud models can Ollama run?",
                                      "--top-k", "1", "--doc-type", "release_note", "--repo", "ollama/ollama"])
    main()

    out = capsys.readouterr().out
    assert "clef:cloud" in out and "duckdb" not in out.lower()


def test_serve_command_starts_uvicorn_with_the_parsed_options(indexed, monkeypatch):
    monkeypatch.setenv("PORT", "9090")                     # Cloud Run's port is the default
    monkeypatch.setenv("FOMO_LOG_FORMAT", "text")
    monkeypatch.delenv("FOMO_RAG_INDEX_URI", raising=False)
    monkeypatch.setattr(sys, "argv", ["rag", "serve", "--host", "0.0.0.0", "--no-warmup"])
    runs = fake_uvicorn_run(monkeypatch)

    with restored_root_logger():
        main()

    ((app, kwargs),) = runs
    assert kwargs == {"host": "0.0.0.0", "port": 9090}     # text logs: uvicorn keeps its own log config
    assert TestClient(app).get("/health").json()["chunks"] == indexed


def test_serve_downloads_the_published_index_and_warms_up_first(indexed, store, tmp_path, monkeypatch):
    archive = tmp_path / "index.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(store / "vector_db", arcname="vector_db")
    downloads = []

    def download(uri, dest):
        downloads.append(uri)
        shutil.copyfile(archive, dest)

    monkeypatch.setattr("rag.fetch_index.gcs_download", download)
    monkeypatch.setenv("FOMO_CHROMA_PATH", str(tmp_path / "cloudrun" / "vector_db"))
    monkeypatch.setenv("FOMO_RAG_INDEX_URI", URI)
    monkeypatch.setenv("FOMO_LOG_FORMAT", "json")
    warmups = []
    original_query = Collection.query

    def spy_query(self, *args, **kwargs):
        warmups.append(kwargs.get("query_texts"))
        return original_query(self, *args, **kwargs)

    monkeypatch.setattr(Collection, "query", spy_query)
    runs = fake_uvicorn_run(monkeypatch)

    with restored_root_logger():
        serve(argparse.Namespace(host="127.0.0.1", port=8001, no_warmup=False))

    assert downloads == [URI] and warmups == [["warm up"]]
    ((app, kwargs),) = runs
    assert kwargs == {"host": "127.0.0.1", "port": 8001, "log_config": None}   # JSON logs: one handler for all
    health = TestClient(app).get("/health").json()
    assert health["chunks"] == indexed and health["index"] == URI
