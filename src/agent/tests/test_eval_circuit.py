"""The evaluation circuit breaker (agent/circuit.py, agent/evaluate.py): a run stops when the provider denies
access, keeps what it scored and exits nonzero. Scripted models and SDK error objects only; no network."""
import importlib.util
import json
import re
import sys
import types
from pathlib import Path

import httpx
import pytest
from google.genai import errors

import agent.evaluate as ev
from agent import __main__ as cli, llm
from agent.circuit import CircuitBreaker, CircuitOpen, classify
from agent.evaluate import EXIT_MODEL_FAILURE, evaluate, fill_expected
from agent.tracking import log_eval, run_name, summarize

from test_llm_providers import flaky
from test_workflow import plan

ROOT = Path(__file__).resolve().parents[3]
POLICY_TEXT = "Request rejected in accordance with our terms of use and policies."   # as returned in November 2026


def api_error(code, status, message):
    cls = errors.ServerError if code >= 500 else errors.ClientError
    return cls(code, {"error": {"code": code, "message": message, "status": status}})


def policy_403():
    return api_error(403, "PERMISSION_DENIED", POLICY_TEXT)


def iam_403():
    return api_error(403, "PERMISSION_DENIED", "Permission 'aiplatform.endpoints.predict' denied on resource "
                                               "'//aiplatform.googleapis.com/projects/p/locations/us/endpoints/1'.")


ORDINARY = {"timeout": httpx.ReadTimeout("The read operation timed out"),
            "quota": api_error(429, "RESOURCE_EXHAUSTED", "Resource exhausted. Please try again later."),
            "unavailable": api_error(503, "UNAVAILABLE", "The model is overloaded."),
            "other": api_error(400, "INVALID_ARGUMENT", "bad request")}


def bench(n=4):
    return {"version": "t", "snapshot_date": "2026-10-14", "questions": [
        {"id": f"q{i}", "category": "c", "question": f"Question number {i}?", "expected_behavior": "answer",
         "reference_answer": "r", "must_address": ["a point"], "red_flags": []} for i in range(1, n + 1)]}


class Model:
    """The agent's model and the judge in one: plans each question as a one-row query, answers "an answer" and
    judges it as covered. Records every call as (step, question number) and raises `error` on the calls that
    `fail` selects."""

    def __init__(self, fail=lambda step, n: False, error=None):
        self.calls, self.fail, self.error = [], fail, error

    def __call__(self, prompt):
        step = prompt.split("\n", 1)[0].removeprefix("TASK: ")
        n = int(re.search(r"Question number (\d+)\?", prompt).group(1))
        self.calls.append((step, n))
        if self.fail(step, n):
            raise self.error
        if step == "plan":
            return json.dumps(plan(sql="SELECT 1 AS x"))
        if step == "answer":
            return json.dumps({"answer": "an answer"})
        return json.dumps({"addressed": ["yes"], "red_flags": [], "comment": "ok"})


def at(step, n):
    return lambda s, i: (s, i) == (step, n)


Q1 = [("plan", 1), ("answer", 1), ("judge", 1)]


def run(model, con, n=4, **kw):
    return evaluate(bench(n), con, agent="workflow", llm=model, judge_llm=model, **kw)


# ---------- a run without provider errors ----------

def test_a_run_without_provider_errors_scores_every_question_as_before(con):
    m = Model()
    report = run(m, con, n=2)
    assert m.calls == Q1 + [("plan", 2), ("answer", 2), ("judge", 2)]
    # the report of earlier versions, plus two keys that say the run was complete and the over-refusal rate
    assert set(report) == {"agent", "run_at", "benchmark", "scoring", "per_category", "items", "skipped",
                           "lenient", "rubric", "model_calls", "stopped", "over_refusal"}
    assert report["stopped"] is None
    assert report["model_calls"] == {"sent": 6, "succeeded": 6, "failed": {}, "blocked": 0}
    assert report["per_category"] == {"c": {"correct": 2}} and report["lenient"] == {"correct": 2}
    assert report["rubric"] == {"c": {"judged": 2, "failed": 0, "coverage": 1.0, "red_flags": 0, "passed": 2}}
    assert report["items"][0] == {
        "id": "q1", "category": "c", "expected": "answer", "got": "answer", "result": "correct",
        "sql": "SELECT 1 AS x", "error": None, "message": "an answer", "n_rows": 1,
        "result_lenient": "correct", "definition": "",
        "judge": {"coverage": 1.0, "addressed": [1.0], "red_flags_hit": 0, "red_flags": [], "passed": True,
                  "comment": "ok"}}
    assert not ev.model_failure(report)


# ---------- the provider denies access ----------

def test_a_403_at_the_plan_call_stops_the_run_without_judging_that_question(con):
    m = Model(at("plan", 2), policy_403())
    report = run(m, con)
    assert m.calls == Q1 + [("plan", 2)]           # no answer or judge call for q2, and q3 and q4 are never sent
    assert [it["id"] for it in report["items"]] == ["q1"]
    assert report["items"][0]["judge"]["passed"] and "model_errors" not in report["items"][0]
    s = report["stopped"]
    assert s["reason"] == "policy_restriction" and s["step"] == "plan" and s["question_id"] == "q2"
    assert s["completed"] == 1 and s["not_run"] == ["q2", "q3", "q4"]
    assert s["error"].startswith("ClientError: 403 PERMISSION_DENIED.") and POLICY_TEXT in s["error"]
    assert report["model_calls"] == {"sent": 4, "succeeded": 3, "failed": {"policy_restriction": 1}, "blocked": 0}
    # what was scored before the stop is all there, and only that
    assert report["per_category"] == {"c": {"correct": 1}} and report["rubric"]["c"]["judged"] == 1
    assert ev.model_failure(report)


def test_a_403_at_the_answer_call_stops_the_run_and_its_written_out_result_is_not_judged(con):
    """The workflow hides this failure: it returns behavior "answer" with the rows written out and error None."""
    m = Model(at("answer", 2), policy_403())
    report = run(m, con)
    assert m.calls == Q1 + [("plan", 2), ("answer", 2)]
    assert [it["id"] for it in report["items"]] == ["q1"]
    assert report["stopped"]["step"] == "answer" and report["stopped"]["question_id"] == "q2"
    assert report["stopped"]["not_run"] == ["q2", "q3", "q4"]


def test_a_403_at_the_judge_call_keeps_the_agents_result_and_stops(con):
    m = Model(at("judge", 2), policy_403())
    report = run(m, con)
    assert m.calls == Q1 + [("plan", 2), ("answer", 2), ("judge", 2)]
    assert [it["id"] for it in report["items"]] == ["q1", "q2"]
    q2 = report["items"][1]
    assert q2["result"] == "correct" and q2["message"] == "an answer"     # the agent did answer q2
    assert q2["judge"]["error"].startswith("ClientError: 403") and q2["model_errors"][0]["step"] == "judge"
    s = report["stopped"]
    assert (s["reason"], s["step"], s["question_id"], s["completed"]) == ("policy_restriction", "judge", "q2", 2)
    assert s["not_run"] == ["q3", "q4"]
    assert report["rubric"]["c"] == {"judged": 1, "failed": 1, "coverage": 1.0, "red_flags": 0, "passed": 1}


def test_a_403_at_the_sql_retry_stops_the_run(con):
    def model(prompt):
        calls.append(prompt)
        if "previous SQL failed" in prompt:
            raise policy_403()
        return json.dumps(plan(sql="SELECT nope FROM repos"))
    calls = []
    report = evaluate(bench(3), con, agent="workflow", llm=model)
    assert len(calls) == 2 and report["items"] == []
    assert report["stopped"]["step"] == "plan" and report["stopped"]["not_run"] == ["q1", "q2", "q3"]


def test_a_403_from_the_answer_model_is_a_permission_error_not_a_policy_one(con, monkeypatch):
    """LLM_ANSWER_MODEL (a tuned endpoint) answers through its own function; a 403 that does not cite the terms
    of use stops the run too, under its own name."""
    def answer_model(prompt):
        raise iam_403()
    m = Model()
    monkeypatch.setattr(ev, "get_llm", lambda: m)
    monkeypatch.setattr(ev, "get_answer_llm", lambda: answer_model)
    report = evaluate(bench(3), con, agent="workflow", judge_llm=m)
    assert m.calls == [("plan", 1)] and report["items"] == []
    assert report["stopped"]["reason"] == "permission_denied" and report["stopped"]["step"] == "answer"
    assert report["model_calls"]["failed"] == {"permission_denied": 1}


def test_the_baseline_agent_stops_and_keeps_its_results_too(con):
    b = {"version": "t", "snapshot_date": "2026-10-15", "questions": [
        {"id": f"x{i}", "category": "c", "question": f"Question number {i}?", "expected_behavior": "answer",
         "gold_sql": "SELECT 1 AS n"} for i in (1, 2, 3)]}
    fill_expected(b, con)
    seen = []

    def model(prompt):
        seen.append(prompt)
        if "Question number 2?" in prompt:
            raise policy_403()
        return json.dumps({"behavior": "answer", "sql": "SELECT 1 AS n", "message": ""})

    report = evaluate(b, con, llm=model)
    assert len(seen) == 2 and [(it["id"], it["result"]) for it in report["items"]] == [("x1", "correct")]
    assert report["stopped"]["step"] == "baseline" and report["stopped"]["not_run"] == ["x2", "x3"]

    def slow(prompt):
        raise httpx.ReadTimeout("The read operation timed out")
    with pytest.raises(httpx.ReadTimeout):   # any other failed call still ends a baseline run, as before
        evaluate(b, con, llm=slow)


def test_the_baseline_agents_default_model_goes_through_the_breaker(con, monkeypatch):
    monkeypatch.setenv("FOMO_LLM", "fake")   # `agent evaluate` with no arguments: llm.complete, here the offline one
    b = {"version": "t", "snapshot_date": "2026-10-15", "questions": [
        {"id": "x1", "category": "c", "question": "Which repos have the most stars?", "expected_behavior": "answer",
         "gold_sql": "SELECT repo_name, domain, stars_total FROM repos ORDER BY stars_total DESC LIMIT 5"}]}
    fill_expected(b, con)
    report = evaluate(b, con)
    assert report["items"][0]["result"] == "correct" and report["stopped"] is None
    assert report["model_calls"] == {"sent": 1, "succeeded": 1, "failed": {}, "blocked": 0}


def test_a_policy_403_is_one_request_through_the_real_client_code(con, monkeypatch):
    """llm.complete does not retry a 403, and the run sends nothing after it."""
    models = flaky(monkeypatch, *[policy_403() for _ in range(20)])
    with pytest.raises(errors.ClientError):
        llm.complete("hi")
    assert models.calls == 1
    report = evaluate(bench(5), con, agent="workflow", judge_llm=llm.get_llm())   # the models `agent evaluate` uses
    assert models.calls == 2 and report["stopped"]["reason"] == "policy_restriction"
    assert report["model_calls"]["sent"] == 1 and len(report["stopped"]["not_run"]) == 5


# ---------- failures that must not stop a run ----------

@pytest.mark.parametrize("kind", sorted(ORDINARY))
def test_an_ordinary_failed_call_is_recorded_and_the_run_goes_on(con, kind):
    m = Model(at("plan", 2), ORDINARY[kind])
    report = run(m, con)
    assert report["stopped"] is None and [it["id"] for it in report["items"]] == ["q1", "q2", "q3", "q4"]
    q2 = report["items"][1]
    assert q2["got"] == "error" and q2["error"].startswith("LLM call failed: ")
    assert [(e["step"], e["kind"]) for e in q2["model_errors"]] == [("plan", kind)]
    assert ("judge", 2) in m.calls                   # an agent error is still judged, as before
    assert all("model_errors" not in it for it in report["items"] if it["id"] != "q2")
    assert report["model_calls"] == {"sent": 11, "succeeded": 10, "failed": {kind: 1}, "blocked": 0}
    assert not ev.model_failure(report)


def test_wrong_answers_and_bad_replies_are_not_model_failures(con):
    def model(prompt):
        if prompt.startswith("TASK: answer"):
            return json.dumps({"answer": "A 403 PERMISSION_DENIED is what " + POLICY_TEXT + " looks like."})
        if "Question number 1?" in prompt:
            return "not json"                                           # no valid reply
        if "Question number 2?" in prompt:
            return json.dumps(plan(sql="DROP TABLE repos"))             # unsafe SQL, twice
        if "Question number 3?" in prompt:
            return json.dumps(plan("refuse", message="I can't."))       # the wrong behavior
        return json.dumps(plan(sql="SELECT 1 AS x"))                    # an answer that quotes the provider's text

    class Down:   # a retriever that is refused is not the model being refused
        name = "down"

        def retrieve(self, query, k=5):
            raise policy_403()

    report = evaluate(bench(4), con, agent="workflow", llm=model, retriever=Down())
    assert report["stopped"] is None and len(report["items"]) == 4
    assert [it["got"] for it in report["items"]] == ["error", "error", "refuse", "answer"]
    assert all("model_errors" not in it for it in report["items"])
    assert report["model_calls"]["failed"] == {} and not ev.model_failure(report)


@pytest.mark.parametrize("exc, kind", [
    (policy_403(), "policy_restriction"),
    (api_error(403, "PERMISSION_DENIED", "Violation of the Terms of Service."), "policy_restriction"),
    (iam_403(), "permission_denied"),
    (api_error(403, "PERMISSION_DENIED", "Vertex AI API has not been used in project p or it is disabled."),
     "permission_denied"),
    (api_error(403, "PERMISSION_DENIED", "Request is prohibited by organization's policy."), "permission_denied"),
    (ORDINARY["quota"], "quota"), (ORDINARY["unavailable"], "unavailable"), (ORDINARY["timeout"], "timeout"),
    (TimeoutError("timed out"), "timeout"), (ORDINARY["other"], "other"),
    (api_error(404, "NOT_FOUND", "Endpoint not found."), "other"),
    (RuntimeError("GCP_PROJECT is not set"), "other"),
    (RuntimeError("the upstream said 403 PERMISSION_DENIED, " + POLICY_TEXT), "other"),   # text alone is not a 403
])
def test_classify(exc, kind):
    assert classify(exc) == kind


def test_an_open_breaker_sends_nothing_more():
    sent = []
    b = CircuitBreaker()

    def refused(prompt):
        sent.append(prompt)
        raise policy_403()
    guarded = b.guard(refused, "plan")
    with pytest.raises(errors.ClientError):      # the caller gets the provider's own error
        guarded("TASK: answer\n...")
    with pytest.raises(CircuitOpen, match="policy_restriction"):
        guarded("TASK: answer\n...")
    with pytest.raises(CircuitOpen):
        b.guard(lambda p: "{}", "judge")("TASK: judge\n...")   # every function of the run shares the breaker
    assert len(sent) == 1 and b.stopped["step"] == "answer"
    assert b.calls() == {"sent": 1, "succeeded": 0, "failed": {"policy_restriction": 1}, "blocked": 2}


# ---------- run controls ----------

def test_limit_runs_only_the_first_questions_and_says_so(con):
    m = Model()
    report = run(m, con, limit=2)
    assert [it["id"] for it in report["items"]] == ["q1", "q2"] and len(m.calls) == 6
    assert report["limit"] == 2 and report["stopped"] is None
    assert "limit" not in run(Model(), con)


def test_the_call_budget_stops_the_run_before_the_next_call(con):
    m = Model()
    report = run(m, con, max_llm_calls=4)
    assert m.calls == Q1 + [("plan", 2)]             # the fifth call is not sent
    assert [it["id"] for it in report["items"]] == ["q1"]
    s = report["stopped"]
    assert s["reason"] == "call_budget" and s["question_id"] == "q2" and s["not_run"] == ["q2", "q3", "q4"]
    assert report["model_calls"] == {"sent": 4, "succeeded": 4, "failed": {}, "blocked": 1}
    assert run(Model(), con, max_llm_calls=12)["stopped"] is None   # 4 questions x 3 calls fit exactly


# ---------- the command: exit code, report files, summary ----------

@pytest.fixture
def cli_run(con, tmp_path, monkeypatch, capsys):
    """Run `agent evaluate --agent workflow --judge` on bench(4) with `model` as every model of the run."""
    path = tmp_path / "bench.json"
    path.write_text(json.dumps(bench(4)))
    monkeypatch.setattr(ev.sqlguard, "connect_readonly", lambda *a, **k: con)
    monkeypatch.setattr(ev, "RESULTS", tmp_path / "results")
    monkeypatch.setattr(ev, "get_retriever", lambda: None)
    monkeypatch.setattr(ev, "get_answer_llm", lambda: None)

    def go(model, *extra):
        monkeypatch.setattr(ev, "get_llm", lambda: model)
        out = tmp_path / "artifact" / "report"
        code = cli.main(["evaluate", "--bench", str(path), "--agent", "workflow", "--judge",
                         "--report-out", str(out), *extra])
        saved = max((tmp_path / "results").glob("*.json"), key=lambda p: p.stat().st_mtime_ns)
        assert json.loads(saved.read_text()) == json.loads(out.read_text())   # both copies are written
        return code, json.loads(out.read_text()), capsys.readouterr().out
    return go


def test_the_command_exits_zero_on_a_complete_run(cli_run):
    code, report, printed = cli_run(Model())
    assert code == 0 and report["stopped"] is None and len(report["items"]) == 4
    assert "model calls: 12 sent, 12 succeeded" in printed and "STOPPED" not in printed


def test_the_command_exits_nonzero_and_still_writes_the_partial_report(cli_run):
    code, report, printed = cli_run(Model(at("plan", 3), policy_403()))
    assert code == EXIT_MODEL_FAILURE == 3
    assert [it["id"] for it in report["items"]] == ["q1", "q2"] and report["stopped"]["not_run"] == ["q3", "q4"]
    assert "STOPPED at q3 (plan call): policy_restriction. 2 questions scored, 2 not run" in printed
    assert POLICY_TEXT in printed and "failed: 1 policy_restriction" in printed


def test_the_command_exits_nonzero_when_no_model_call_succeeded(cli_run):
    code, report, printed = cli_run(Model(lambda step, n: True, ORDINARY["timeout"]))
    assert code == EXIT_MODEL_FAILURE and report["stopped"] is None and len(report["items"]) == 4
    assert report["model_calls"] == {"sent": 8, "succeeded": 0, "failed": {"timeout": 8}, "blocked": 0}
    assert "No model call succeeded" in printed


def test_the_command_takes_limit_and_the_call_budget(cli_run):
    code, report, printed = cli_run(Model(), "--limit", "1")
    assert code == 0 and report["limit"] == 1 and [it["id"] for it in report["items"]] == ["q1"]
    assert "smoke run: only the first 1 questions" in printed
    code, report, _ = cli_run(Model(), "--max-llm-calls", "5")
    assert code == EXIT_MODEL_FAILURE and report["stopped"]["reason"] == "call_budget"
    with pytest.raises(SystemExit):
        cli_run(Model(), "--limit", "0")


def test_a_stopped_run_is_still_logged_before_the_command_fails(cli_run, monkeypatch):
    import agent.tracking as tracking
    logged = {}
    monkeypatch.setattr(tracking, "log_eval",
                        lambda report, config: logged.update(report=report, config=config) or "https://wandb/run")
    code, report, printed = cli_run(Model(at("judge", 1), policy_403()), "--wandb", "--limit", "3")
    assert code == EXIT_MODEL_FAILURE and "W&B: https://wandb/run" in printed
    assert logged["config"]["limit"] == 3 and logged["report"]["stopped"]["not_run"] == ["q2", "q3"]
    assert summarize(logged["report"])["n_not_run"] == 2


def test_the_wandb_summary_marks_a_stopped_run(con):
    report = run(Model(at("plan", 2), policy_403()), con)
    s = summarize(report)
    assert s["stopped"] == "policy_restriction" and s["n_not_run"] == 3 and s["n_items"] == 1
    assert "stopped" not in summarize(run(Model(), con)) and "n_not_run" not in summarize(run(Model(), con))


def test_a_stopped_run_is_marked_in_the_wandb_run_list(con, monkeypatch):
    """log_eval with a stand-in for the wandb module: no W&B call, and the agent's test environment has no wandb."""
    calls = {}

    class Run:
        url = "https://wandb/run/1"

        def __init__(self):
            self.summary = {}

        def log(self, data):
            calls["logged"] = list(data)

        def finish(self, exit_code=None):
            calls["exit_code"] = exit_code

    def init(**kw):
        calls["init"], calls["run"] = kw, Run()
        return calls["run"]

    fake = types.ModuleType("wandb")
    fake.init, fake.Table = init, lambda columns, data: {"columns": columns, "data": data}
    monkeypatch.setitem(sys.modules, "wandb", fake)
    config = {"benchmark_file": "questions_ms3.json", "agent": "workflow", "split": "test",
              "answer_model": "gemini-3.8-flash", "limit": None}
    full = run(Model(), con)
    assert run_name(full, config) == "eval-questions_ms3.json-workflow-test-answer-gemini-3.8-flash"   # as before
    assert log_eval(full, config) == "https://wandb/run/1"
    assert calls["exit_code"] is None and calls["logged"] == ["items"] and "stopped" not in calls["run"].summary
    log_eval(run(Model(at("plan", 2), policy_403()), con, limit=3), {**config, "limit": 3})
    assert calls["init"]["name"] == "eval-questions_ms3.json-workflow-test-answer-gemini-3.8-flash-limit3-stopped"
    assert calls["exit_code"] == 1                                        # listed as failed
    assert calls["run"].summary["stopped"] == "policy_restriction" and calls["run"].summary["n_not_run"] == 2


def test_the_report_comparison_names_a_stopped_run(tmp_path, capsys):
    """benchmark/evaluation/analyze_eval.py pairs runs on the questions they share, so a run that stopped early
    would only shrink the paired set; it has to say so."""
    spec = importlib.util.spec_from_file_location("analyze_eval", ROOT / "benchmark/evaluation/analyze_eval.py")
    analyze = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(analyze)
    deployed = ROOT / "benchmark/evaluation/report_deployed.json"
    analyze.main([str(deployed), str(ROOT / "benchmark/evaluation/report_base.json")])
    assert "is not a full evaluation" not in capsys.readouterr().out      # the committed reports predate `stopped`
    base = json.loads((ROOT / "benchmark/evaluation/report_base.json").read_text(encoding="utf-8"))
    ids = [it["id"] for it in base["items"]]
    base["items"] = base["items"][:60]
    base["stopped"] = {"reason": "policy_restriction", "step": "plan", "error": "ClientError: 403", "question_id": ids[60],
                       "completed": 60, "not_run": ids[60:]}
    (tmp_path / "report_base.json").write_text(json.dumps(base))
    analyze.main([str(deployed), str(tmp_path / "report_base.json")])
    out = capsys.readouterr().out
    assert "**`base` is not a full evaluation**: the run stopped early (policy_restriction, at the plan call)" in out
    assert f"after scoring 60 questions; the {len(ids) - 60} it did not run" in out and "Paired set: **60 items**" in out


# ---------- reading the benchmark file ----------

TEXT = "Which repos gained ≥ 100 stars in Île-de-France? 名前"   # 名 has UTF-8 bytes that cp1252 cannot decode


@pytest.fixture
def code_page(monkeypatch):
    """Path.read_text / write_text default to a Windows code page, as they do on Windows, on every platform."""
    read, write = Path.read_text, Path.write_text
    monkeypatch.setattr(Path, "read_text",
                        lambda self, encoding=None, *a, **k: read(self, encoding or "cp1252", *a, **k))
    monkeypatch.setattr(Path, "write_text",
                        lambda self, data, encoding=None, *a, **k: write(self, data, encoding or "cp1252", *a, **k))


def test_the_benchmark_file_is_read_and_written_as_utf8_on_any_platform(con, tmp_path, monkeypatch, code_page):
    """`agent evaluate` on Windows could not read questions_ms3.json: it has characters outside the code page."""
    b = {"version": "t", "snapshot_date": "2026-10-15", "questions": [
        {"id": "x1", "category": "c", "question": TEXT, "expected_behavior": "answer", "gold_sql": "SELECT 1 AS n"}]}
    path = tmp_path / "bench.json"
    path.write_text(json.dumps(b, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(UnicodeDecodeError):
        path.read_text()                                   # what a read without an encoding does there
    monkeypatch.setattr(ev.sqlguard, "connect_readonly", lambda *a, **k: con)
    monkeypatch.setattr(ev, "RESULTS", tmp_path / "results")
    assert cli.main(["evaluate", "--bench", str(path), "--fill-expected"]) == 0
    filled = json.loads(path.read_bytes().decode("utf-8"))  # written back as UTF-8, the text intact
    assert filled["questions"][0]["question"] == TEXT and filled["questions"][0]["expected_result"]["rows"] == [[1]]
    assert cli.main(["evaluate", "--bench", str(path), "--agent", "gold"]) == 0
