"""Cloud Run serving: one structured log entry per /ask, and the data download before `serve` starts."""
import gzip
import json
import logging

from fastapi.testclient import TestClient

from agent import logs
from agent.api import create_app
from agent.fetch_data import fetch
from agent.llm import get_llm
from agent.retrieval import CorpusRetriever, FakeRetriever


def test_ask_logs_one_structured_entry(db_path, caplog):
    client = TestClient(create_app(db_path=db_path, llm=get_llm("fake"), retriever=FakeRetriever()))
    with caplog.at_level(logging.INFO, logger="agent.api"):
        client.post("/ask", json={"question": "Which repos have the most stars?"})
    (rec,) = [r for r in caplog.records if r.name == "agent.api"]
    f = rec.fields
    assert rec.levelno == logging.INFO and f["event"] == "ask" and f["behavior"] == "answer"
    assert f["latency_ms"] >= 0 and "plan" in f["steps_ms"] and f["llm_calls"] >= 1
    assert f["question_chars"] == len("Which repos have the most stars?") and "question" not in f
    # the JSON formatter turns that record into one line Cloud Logging can parse
    line = json.loads(logs.JsonFormatter().format(rec))
    assert line["severity"] == "INFO" and line["behavior"] == "answer" and line["message"].startswith("ask ")


def test_failed_request_is_logged_as_error(tmp_path, caplog):
    client = TestClient(create_app(db_path=tmp_path / "missing.duckdb", llm=get_llm("fake")))
    with caplog.at_level(logging.INFO, logger="agent.api"):
        client.post("/ask", json={"question": "anything"})
    assert [r.levelno for r in caplog.records if r.name == "agent.api"] == [logging.ERROR]


def test_json_logs_are_the_default_on_cloud_run(monkeypatch):
    assert not logs.json_enabled()
    monkeypatch.setenv("K_SERVICE", "fomo-agent-api")
    assert logs.json_enabled()
    monkeypatch.setenv("FOMO_LOG_FORMAT", "text")
    assert not logs.json_enabled()


def test_fetch_copies_the_latest_version(tmp_path):
    doc = {"doc_id": "gh_readme:1", "doc_type": "readme", "repo_name": "a/b", "title": "a/b README", "text": "hello"}
    bucket = {
        "gs://b/serving/latest.json": json.dumps({"data_version": "v2", "prefix": "gs://b/serving/v2"}).encode(),
        "gs://b/serving/v2/fomo.duckdb": b"db-bytes",
        "gs://b/serving/v2/docs.jsonl.gz": gzip.compress((json.dumps(doc) + "\n").encode()),
        "gs://b/serving/v2/hot.json": b"{}",
    }
    version = fetch("gs://b/serving/", tmp_path / "data/fomo.duckdb", tmp_path / "data", read=bucket.__getitem__)
    assert version == "v2"
    assert (tmp_path / "data/fomo.duckdb").read_bytes() == b"db-bytes"
    assert not list((tmp_path / "data").glob("*.part"))
    # the retriever reads the compressed documents as they come from the bucket
    assert [c.id for c in CorpusRetriever(tmp_path / "data").chunks] == ["gh_readme:1"]
    # a pinned version (the snapshot a benchmark was written on) skips latest.json
    del bucket["gs://b/serving/latest.json"]
    assert fetch("gs://b/serving", tmp_path / "pinned/fomo.duckdb", tmp_path / "pinned", read=bucket.__getitem__,
                 version="v2") == "v2"


def test_log_entries_name_the_data_version_the_exporter_wrote(tmp_path):
    import duckdb
    from agent.api import data_version
    con = duckdb.connect(str(tmp_path / "m.duckdb"))
    con.execute("CREATE TABLE export_meta (exported_at TIMESTAMP, corpus_data_version VARCHAR, note VARCHAR)")
    con.execute("INSERT INTO export_meta VALUES ('2026-10-28 04:37:02', 'fa1124059b1db141', 'x')")
    assert data_version(con) == "fa1124059b1db141"
    assert data_version(duckdb.connect()) is None   # databases without export_meta
