"""`training evaluate` when the provider denies the model calls: the command a pipeline step runs must exit
nonzero, send nothing more and still write its report. Scripted models; offline, no GCP or W&B calls."""
import json
import os
from pathlib import Path

import pytest
from google.genai import errors

from training.__main__ import main

ROOT = Path(__file__).resolve().parents[3]
ENV = ("LLM_ANSWER_MODEL", "GCP_ANSWER_LOCATION", "FOMO_DB_PATH", "FOMO_CORPUS_DIR", "FOMO_RETRIEVER",
       "FOMO_RETRIEVER_URL", "FOMO_LLM")


@pytest.fixture(autouse=True)
def restore(monkeypatch, tmp_path):
    """`training evaluate` sets the agent's environment and changes into the repo root; undo both afterwards
    (monkeypatch.delenv does not take back a variable that was unset before and set during the test)."""
    before = {k: os.environ.pop(k, None) for k in ENV}
    monkeypatch.chdir(tmp_path)
    yield
    for k, v in before.items():
        os.environ.pop(k, None)
        if v is not None:
            os.environ[k] = v


def test_the_exit_code_and_the_run_controls_pass_through(monkeypatch, tmp_path):
    import agent.__main__ as agent_cli
    seen = {}
    monkeypatch.setattr(agent_cli, "main", lambda argv: seen.update(argv=argv) or 3)
    assert main(["evaluate", "--no-fetch", "--no-wandb", "--data-dir", str(tmp_path),
                 "--limit", "5", "--max-llm-calls", "20"]) == 3          # what `agent evaluate` returned
    argv = seen["argv"]
    assert argv[argv.index("--limit") + 1] == "5" and argv[argv.index("--max-llm-calls") + 1] == "20"
    main(["evaluate", "--no-fetch", "--no-wandb", "--data-dir", str(tmp_path)])
    assert "--limit" not in seen["argv"] and "--max-llm-calls" not in seen["argv"]   # a full run by default


def test_a_policy_403_fails_the_evaluation_step_after_one_call(monkeypatch, tmp_path):
    """The whole step, on the real benchmark and test split (85 questions), with the agent's real evaluation
    code: the first model call is refused, so the command returns 3 having sent one call and no judge call."""
    import agent.evaluate as ev
    from agent import sqlguard
    from agent.fakes import build_fake_db
    db = build_fake_db(tmp_path / "fomo.duckdb", schema=ROOT / "src/corpus/corpus/metrics_schema.sql")
    connect = sqlguard.connect_readonly
    calls = []

    def refused(prompt):
        calls.append(prompt.split("\n", 1)[0])
        raise errors.ClientError(403, {"error": {
            "code": 403, "status": "PERMISSION_DENIED",
            "message": "Request rejected in accordance with our terms of use and policies."}})

    monkeypatch.setattr(ev.sqlguard, "connect_readonly", lambda *a, **k: connect(db))
    monkeypatch.setattr(ev, "RESULTS", tmp_path / "results")      # not the repo's benchmark/results
    monkeypatch.setattr(ev, "get_retriever", lambda: None)
    monkeypatch.setattr(ev, "get_llm", lambda: refused)           # the agent's model and the judge
    monkeypatch.setattr(ev, "get_answer_llm", lambda: None)
    out = tmp_path / "artifact" / "report"
    code = main(["evaluate", "--no-fetch", "--no-wandb", "--data-dir", str(tmp_path), "--report-out", str(out)])
    assert code == ev.EXIT_MODEL_FAILURE == 3
    assert calls == ["TASK: plan"]
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["split"] == "test" and report["items"] == []
    assert report["stopped"]["reason"] == "policy_restriction" and len(report["stopped"]["not_run"]) == 85
    assert report["model_calls"] == {"sent": 1, "succeeded": 0, "failed": {"policy_restriction": 1}, "blocked": 0}
    assert os.environ["FOMO_RETRIEVER"] == "corpus"   # the step ran with its usual settings
