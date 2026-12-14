"""Functions that call outside services, with fakes in their place: the plain LLMs and `compare` main
(Gemini, Claude, OpenAI), the GCS reader, W&B logging, log setup and the database's data version.
Offline: no network and no credentials; the SDK modules are replaced through sys.modules or monkeypatch."""
import argparse
import json
import logging
import sys
import types

import duckdb
import pytest

from agent import compare, llm as llm_mod, logs, sqlguard, tracking
from agent.evaluate import db_data_version
from agent.fetch_data import gcs_reader


class Recorder:
    """Stands in for an SDK client: any attribute chain ending in a call records it and returns `result`."""

    def __init__(self, result, calls, path=""):
        self._result, self._calls, self._path = result, calls, path

    def __getattr__(self, name):
        return Recorder(self._result, self._calls, f"{self._path}.{name}".lstrip("."))

    def __call__(self, *args, **kwargs):
        self._calls.append((self._path, args, kwargs))
        return self._result


@pytest.fixture
def keep_root_logging():
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    yield
    root.handlers[:] = handlers
    root.setLevel(level)


# ---------- compare.py ----------

def test_plain_gemini_asks_for_plain_text(monkeypatch):
    calls = []
    monkeypatch.setattr(llm_mod, "complete", lambda prompt, **kw: calls.append(kw) or "uv has 80k stars")
    assert compare.plain_gemini("How many stars?") == "uv has 80k stars"
    assert calls == [{"json_mode": False}]


def test_gemini_search_turns_on_google_search(monkeypatch):
    calls, clients = [], []
    monkeypatch.setenv("FOMO_LLM", "gemini")
    monkeypatch.setattr(llm_mod, "_client",
                        lambda provider: clients.append(provider) or Recorder(types.SimpleNamespace(text="web"), calls))
    assert compare.gemini_search("q") == "web"
    (path, _, kw), = calls
    assert clients == ["gemini"] and path == "models.generate_content"
    assert kw["model"] == llm_mod.model_name() and kw["contents"] == "q"
    assert kw["config"].tools[0].google_search is not None


def _fake_anthropic(monkeypatch, resp, made):
    def client(kind):
        return lambda **kw: made.append((kind, kw)) or Recorder(resp, [])
    mod = types.SimpleNamespace(Anthropic=client("api"), AnthropicVertex=client("vertex"))
    monkeypatch.setitem(sys.modules, "anthropic", mod)


def test_plain_claude_with_api_key_joins_text_blocks(monkeypatch):
    made = []
    resp = types.SimpleNamespace(stop_reason="end_turn", content=[
        types.SimpleNamespace(type="thinking", text="hidden"), types.SimpleNamespace(type="text", text="uv: "),
        types.SimpleNamespace(type="text", text="80k")])
    _fake_anthropic(monkeypatch, resp, made)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    assert compare.plain_claude("q") == "uv: 80k"
    assert made == [("api", {})]


def test_plain_claude_on_vertex_reports_refusals(monkeypatch):
    made = []
    _fake_anthropic(monkeypatch, types.SimpleNamespace(stop_reason="refusal", stop_details="policy", content=[]), made)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("GCP_PROJECT", "proj")
    assert compare.plain_claude("q") == "[refused: policy]"
    assert made == [("vertex", {"project_id": "proj", "region": "global"})]


def test_plain_openai_returns_the_message(monkeypatch):
    calls = []
    resp = types.SimpleNamespace(choices=[types.SimpleNamespace(message=types.SimpleNamespace(content="pdm"))])
    monkeypatch.setitem(sys.modules, "openai", types.SimpleNamespace(OpenAI=lambda: Recorder(resp, calls)))
    monkeypatch.delenv("OPENAI_MODEL", raising=False)
    assert compare.plain_openai("q") == "pdm"
    (path, _, kw), = calls
    assert path == "chat.completions.create" and kw["model"] == "gpt-5"
    assert kw["messages"] == [{"role": "user", "content": "q"}]


def test_compare_main_writes_json_and_markdown(db_path, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("FOMO_LLM", "fake")
    monkeypatch.setenv("FOMO_TODAY", "2026-10-15")
    monkeypatch.setattr(sqlguard, "DB_PATH", db_path)
    monkeypatch.setattr(compare, "RESULTS", tmp_path / "results")
    monkeypatch.setitem(compare.PLAIN, "gemini", lambda prompt: "plain")
    questions = tmp_path / "q.json"
    questions.write_text(json.dumps(["Which repos have the most stars?"]))
    assert compare.main(argparse.Namespace(plain="gemini", questions=str(questions))) == 0
    (report,) = (tmp_path / "results").glob("compare_*.json")
    data = json.loads(report.read_text())
    assert data["today"] == "2026-10-15" and data["items"][0]["plain"]["gemini"]["answer"] == "plain"
    assert report.with_suffix(".md").read_text().startswith("# Agent vs plain LLMs")
    assert "| **mean** |" in capsys.readouterr().out


def test_compare_main_rejects_unknown_models(capsys):
    assert compare.main(argparse.Namespace(plain="gemini,llama", questions=None)) == 1
    assert "unknown plain models: ['llama']" in capsys.readouterr().out


# ---------- evaluate.py ----------

def test_db_data_version(con):
    assert db_data_version(con) is None   # fake snapshot: no export_meta
    mem = duckdb.connect()
    mem.execute("CREATE TABLE export_meta (exported_at TIMESTAMP, corpus_data_version VARCHAR, note VARCHAR)")   # metrics_schema.sql
    assert db_data_version(mem) is None
    mem.execute("INSERT INTO export_meta VALUES ('2026-12-13 07:16:38', 'v42', 'x')")
    assert db_data_version(mem) == "v42"


# ---------- fetch_data.py ----------

def test_gcs_reader_reads_the_blob(monkeypatch):
    from google.cloud import storage
    made, calls = [], []

    class Client:
        def __init__(self, project):
            made.append(project)

        def bucket(self, name):
            calls.append(name)
            return types.SimpleNamespace(blob=lambda blob: calls.append(blob) or types.SimpleNamespace(
                download_as_bytes=lambda: b"data"))

    monkeypatch.setenv("GCP_PROJECT", "proj")
    monkeypatch.setattr(storage, "Client", Client)
    read = gcs_reader()
    assert read("gs://my-bucket/serving/v1/hot.json") == b"data"
    assert made == ["proj"] and calls == ["my-bucket", "serving/v1/hot.json"]


# ---------- logs.py ----------

def test_setup_json_logs(monkeypatch, keep_root_logging):
    monkeypatch.setenv("FOMO_LOG_FORMAT", "json")
    assert logs.setup() is True
    root = logging.getLogger()
    (handler,) = root.handlers
    assert isinstance(handler.formatter, logs.JsonFormatter) and root.level == logging.INFO


def test_setup_text_logs(keep_root_logging):
    assert logs.setup() is False
    (handler,) = logging.getLogger().handlers
    assert not isinstance(handler.formatter, logs.JsonFormatter)


# ---------- tracking.py ----------

def test_log_eval_sends_config_summary_and_table(monkeypatch):
    runs = []

    class Run:
        url = "https://wandb.test/run/1"

        def __init__(self, **kw):
            self.init, self.summary, self.logged, self.finished = kw, {}, [], False
            runs.append(self)

        def log(self, data):
            self.logged.append(data)

        def finish(self):
            self.finished = True

    def table(columns, data):
        return {"columns": columns, "data": data}

    monkeypatch.setitem(sys.modules, "wandb", types.SimpleNamespace(init=lambda **kw: Run(**kw), Table=table))
    monkeypatch.delenv("WANDB_PROJECT", raising=False)
    report = {"items": [{"id": "a", "category": "hot", "expected": "answer", "got": "answer", "result": "correct"}]}
    config = {"benchmark_file": "questions_ms2", "agent": "workflow", "split": "test", "answer_model": "gemini-x"}
    assert tracking.log_eval(report, config) == "https://wandb.test/run/1"
    (run,) = runs
    assert run.init["project"] == "fomosavior" and run.init["job_type"] == "eval"
    assert run.init["name"] == "eval-questions_ms2-workflow-test-answer-gemini-x"
    assert run.summary["accuracy"] == 1.0 and run.finished
    assert run.logged == [{"items": {"columns": ["id", "category", "expected", "got", "result", "error"],
                                     "data": [["a", "hot", "answer", "answer", "correct", None]]}}]
