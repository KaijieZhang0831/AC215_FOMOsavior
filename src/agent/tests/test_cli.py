"""The `python -m agent` commands (ask, chat, serve, fake-db) and print_response, offline with the fake LLM.

uvicorn.run and the bucket download are replaced, so `serve` starts no server and reads no bucket.
"""
import argparse
import logging

import duckdb
import pytest
import uvicorn

from agent import __main__ as cli, fetch_data, sqlguard, workflow
from agent.contracts import AgentResponse, Chunk, DataWindow, Table, Trace
from agent.llm import get_llm

QUESTION = "Which repos have the most stars?"


@pytest.fixture
def fake_db(db_path, monkeypatch):
    """FOMO_LLM=fake, and every connect_readonly() of the CLI opens the synthetic snapshot."""
    connect = sqlguard.connect_readonly
    monkeypatch.setenv("FOMO_LLM", "fake")
    monkeypatch.setattr(sqlguard, "connect_readonly", lambda *a, **k: connect(db_path))
    return db_path


@pytest.fixture
def keep_root_logging():
    """logs.setup() replaces the root logger's handlers; put pytest's back afterwards."""
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    yield
    root.handlers[:] = handlers
    root.setLevel(level)


def test_print_response_shows_every_part(con, capsys):
    r = workflow.run(QUESTION, con, llm=get_llm("fake"), today=None, model="fake")
    r = r.model_copy(update={"sources": [Chunk(id="doc-1", text="t", source="s")], "error": "boom",
                             "trace": r.trace.model_copy(update={"answer_error": "timeout"})})
    cli.print_response(r)
    out = capsys.readouterr().out
    assert "behavior: answer" in out and "sql:\n  SELECT repo_name" in out
    assert "repo_name | domain | stars_total" in out and "sources: doc-1" in out
    assert "error:    boom" in out and "answer step failed, result written out instead: timeout" in out
    assert "| model fake |" in out and "plan=" in out


def test_print_response_minimal(capsys):
    r = AgentResponse(session_id="s", question="q", behavior="refuse", answer="no data",
                      table=Table(columns=["n"], rows=[[1]]), data_window=DataWindow(start="a", end="b"),
                      trace=Trace(model="m", llm_calls=1, latency_ms=5))
    cli.print_response(r)
    out = capsys.readouterr().out
    assert out.splitlines()[:2] == ["behavior: refuse", "answer:   no data"]
    assert "[data a..b | model m | 1 LLM calls | 5 ms: ]" in out and "error:" not in out


def test_cmd_ask_prints_the_workflow_answer(fake_db, capsys):
    assert cli.cmd_ask(argparse.Namespace(question=QUESTION, baseline=False, json=False)) == 0
    out = capsys.readouterr().out
    assert out.startswith("behavior: answer") and "[fake LLM]" in out


def test_cmd_ask_json_is_the_api_response(fake_db, capsys):
    assert cli.cmd_ask(argparse.Namespace(question=QUESTION, baseline=False, json=True)) == 0
    r = AgentResponse.model_validate_json(capsys.readouterr().out)
    assert r.behavior == "answer" and r.table.columns == ["repo_name", "domain", "stars_total"]


def test_cmd_ask_baseline(fake_db, capsys):
    assert cli.cmd_ask(argparse.Namespace(question=QUESTION, baseline=True, json=False)) == 0
    out = capsys.readouterr().out
    assert out.startswith("behavior: ") and "message:" in out and "sql:" in out


def test_cmd_chat_runs_until_an_empty_line(fake_db, monkeypatch, capsys):
    lines = iter([QUESTION, ""])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(lines))
    assert cli.cmd_chat(argparse.Namespace()) == 0
    out = capsys.readouterr().out
    assert out.startswith("FOMOsavior chat.") and out.count("behavior: answer") == 1


def test_cmd_chat_stops_on_ctrl_d(fake_db, monkeypatch, capsys):
    def eof(prompt=""):
        raise EOFError
    monkeypatch.setattr("builtins.input", eof)
    assert cli.cmd_chat(argparse.Namespace()) == 0
    assert "behavior:" not in capsys.readouterr().out


def test_cmd_serve_fetches_the_bucket_then_runs_uvicorn(monkeypatch, keep_root_logging):
    calls = {}
    monkeypatch.setenv("FOMO_LLM", "fake")
    monkeypatch.setenv("FOMO_LOG_FORMAT", "json")
    monkeypatch.setenv("FOMO_DATA_BUCKET", "gs://bucket/serving")
    monkeypatch.setattr(fetch_data, "fetch", lambda *a: calls.setdefault("fetch", a))
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: calls.setdefault("run", (app, kw)))
    assert cli.cmd_serve(argparse.Namespace(host="0.0.0.0", port=8080)) == 0
    assert calls["fetch"] == ("gs://bucket/serving", sqlguard.DB_PATH, "data")
    app, kw = calls["run"]
    assert app.title == "FOMOsavior agent" and kw == {"host": "0.0.0.0", "port": 8080, "log_config": None}


def test_cmd_serve_text_logs_without_bucket(monkeypatch, keep_root_logging):
    calls = {}
    monkeypatch.setenv("FOMO_LLM", "fake")
    monkeypatch.setattr(fetch_data, "fetch", lambda *a: pytest.fail("no bucket, nothing to fetch"))
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: calls.setdefault("run", kw))
    assert cli.cmd_serve(argparse.Namespace(host="127.0.0.1", port=8000)) == 0
    assert calls["run"] == {"host": "127.0.0.1", "port": 8000}


def test_cmd_fake_db_builds_a_snapshot(tmp_path, capsys):
    out = tmp_path / "fake.duckdb"
    out.write_bytes(b"old")
    args = argparse.Namespace(out=str(out), schema=None, end="2026-10-14", force=True)
    assert cli.cmd_fake_db(args) == 0
    assert f"wrote {out}" in capsys.readouterr().out
    with duckdb.connect(str(out), read_only=True) as c:
        assert c.execute("SELECT count(*) FROM repos").fetchone()[0] > 0


def test_cmd_fake_db_refuses_the_real_snapshot_path(tmp_path, capsys):
    out = tmp_path / "fomo.duckdb"
    args = argparse.Namespace(out=str(out), schema=None, end="2026-10-14", force=False)
    assert cli.cmd_fake_db(args) == 1
    assert not out.exists() and "refusing to write fake data" in capsys.readouterr().out
