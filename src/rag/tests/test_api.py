"""HTTP retrieval service (FastAPI TestClient): endpoints, validation, the agent's request and log entries."""
import json
import logging

import pytest
from fastapi.testclient import TestClient

from rag.api import create_app
from rag.logs import JsonFormatter


@pytest.fixture
def client(indexed):
    return TestClient(create_app())


def test_retrieve_returns_the_closest_chunks_with_their_documents(client):
    r = client.post("/retrieve", json={"query": "Which cloud models can Ollama run in v0.40.5?", "k": 3})
    assert r.status_code == 200
    body = r.json()
    assert len(body["chunks"]) == 3 and body["took_ms"] >= 0
    first = body["chunks"][0]
    assert "clef:cloud" in first["text"] and first["doc_type"] == "release_note"
    assert (first["repo_name"], first["title"]) == ("ollama/ollama", "ollama/ollama v0.40.5")
    assert first["source_url"].startswith("https://github.com/")
    distances = [c["distance"] for c in body["chunks"]]
    assert distances == sorted(distances)


def test_the_request_the_agent_sends_gets_chunks_its_adapter_can_read(client):
    # src/agent/agent/retrieval.py: HttpRetriever posts {"query", "k"} and reads body["chunks"];
    # to_chunk() recognises a rag result by "section" / "distance" and needs "text"
    r = client.post("/retrieve", json={"query": "what is duckdb", "k": 5})
    chunks = r.json()["chunks"]
    assert r.status_code == 200 and 1 <= len(chunks) <= 5
    for chunk in chunks:
        assert {"text", "source", "section", "distance", "doc_id"} <= set(chunk)
        assert None not in chunk.values()          # absent fields are left out, never sent as null


def test_k_defaults_to_the_agents_five(client, indexed):
    assert len(client.post("/retrieve", json={"query": "database"}).json()["chunks"]) == min(5, indexed)


def test_filters_narrow_the_search(client):
    r = client.post("/retrieve", json={"query": "ollama large models", "k": 10, "doc_type": "hn_story"})
    assert {c["doc_type"] for c in r.json()["chunks"]} == {"hn_story"}
    r = client.post("/retrieve", json={"query": "database", "k": 10, "doc_type": ["readme", "release_note"],
                                       "repo_name": "duckdb/duckdb"})
    assert {(c["doc_type"], c["repo_name"]) for c in r.json()["chunks"]} == {("readme", "duckdb/duckdb")}


@pytest.mark.parametrize("body", [{"query": ""}, {"k": 3}, {"query": "x", "k": 0}, {"query": "x", "k": 51},
                                  {"query": "x" * 2001}], ids=["empty", "missing", "k=0", "k>50", "too long"])
def test_bad_requests_are_rejected(client, body):
    assert client.post("/retrieve", json=body).status_code == 422


def test_health_reports_the_index(client, indexed):
    h = client.get("/health").json()
    assert h["status"] == "ok" and h["chunks"] == indexed
    assert h["collection"] == "fomo_docs" and h["embedding"] == "all-MiniLM-L6-v2"
    assert h["index_path"].endswith("vector_db") and h["index"] == "local"


def test_health_and_log_entries_name_the_downloaded_index(client, caplog, monkeypatch):
    uri = "gs://bucket/rag/vector_db_20261112T230000Z.tar.gz"
    monkeypatch.setenv("FOMO_RAG_INDEX_URI", uri)             # what `serve` downloaded at startup
    assert client.get("/health").json()["index"] == uri
    with caplog.at_level(logging.INFO, logger="rag.api"):
        client.post("/retrieve", json={"query": "duckdb"})
    assert ask_entries(caplog)[0].fields["index"] == uri


def test_an_empty_index_is_reported_and_returns_no_chunks(store):
    client = TestClient(create_app())
    assert client.get("/health").json()["status"] == "empty"
    r = client.post("/retrieve", json={"query": "anything"})
    assert r.status_code == 200 and r.json()["chunks"] == []


# ---------- log entries (what Cloud Logging stores as jsonPayload) ----------

def ask_entries(caplog):
    return [r for r in caplog.records if getattr(r, "fields", {}).get("event") == "retrieve"]


def test_every_request_writes_one_entry_without_the_query_text(client, caplog):
    question = "Which cloud models can Ollama run in v0.40.5?"
    with caplog.at_level(logging.INFO, logger="rag.api"):
        client.post("/retrieve", json={"query": question, "k": 3, "doc_type": "release_note"})
    (record,) = ask_entries(caplog)
    fields = record.fields
    assert record.levelno == logging.INFO
    assert fields["k"] == 3 and fields["returned"] == 2 and fields["query_chars"] == len(question)
    assert 0 <= fields["top_distance"] < 1 and fields["latency_ms"] >= 0
    assert fields["filters"] == {"doc_type": "release_note"} and fields["error"] is None
    line = JsonFormatter().format(record)                    # the line Cloud Run would print
    entry = json.loads(line)
    assert entry["severity"] == "INFO" and entry["event"] == "retrieve" and entry["logger"] == "rag.api"
    assert question not in line and "Ollama" not in line


def test_finding_nothing_is_a_warning(client, caplog):
    with caplog.at_level(logging.INFO, logger="rag.api"):
        r = client.post("/retrieve", json={"query": "duckdb", "repo_name": "nobody/nothing"})
    assert r.json()["chunks"] == []
    (record,) = ask_entries(caplog)
    assert record.levelno == logging.WARNING and record.fields["returned"] == 0
    assert record.fields["top_distance"] is None


def test_a_failing_store_is_a_503_and_an_error_entry(caplog):
    class BrokenCollection:
        def count(self):
            return 0

        def query(self, **kwargs):
            raise RuntimeError("index file is corrupt")

    client = TestClient(create_app(BrokenCollection()))
    with caplog.at_level(logging.INFO, logger="rag.api"):
        r = client.post("/retrieve", json={"query": "anything"})
    assert r.status_code == 503 and "index file is corrupt" in r.json()["detail"]
    (record,) = ask_entries(caplog)
    assert record.levelno == logging.ERROR and record.fields["error"] == "RuntimeError: index file is corrupt"
    assert json.loads(JsonFormatter().format(record))["severity"] == "ERROR"


def test_log_format_follows_the_environment(monkeypatch):
    from rag import logs

    monkeypatch.delenv("FOMO_LOG_FORMAT", raising=False)
    monkeypatch.delenv("K_SERVICE", raising=False)
    assert logs.json_enabled() is False
    monkeypatch.setenv("K_SERVICE", "fomo-rag-api")          # set by Cloud Run
    assert logs.json_enabled() is True
    monkeypatch.setenv("FOMO_LOG_FORMAT", "text")
    assert logs.json_enabled() is False
