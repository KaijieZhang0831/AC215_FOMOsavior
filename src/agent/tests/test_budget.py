"""Caps on the model calls of benchmark runs (agent/budget.py, the pacing in agent/circuit.py and how
`agent evaluate` applies them). Scripted models, a clock the test moves and a ledger file in tmp_path; no network."""
import json

import pytest

import agent.evaluate as ev
from agent import __main__ as cli
from agent.budget import (DEFAULT_DAILY_CALLS, DEFAULT_MAX_CALLS, DEFAULT_MIN_INTERVAL_S, KEEP_DAYS, Ledger,
                          RunLimits, account, today)
from agent.circuit import CircuitBreaker
from agent.evaluate import EXIT_MODEL_FAILURE

from test_eval_circuit import Model, Q1, bench, run


# ---------- pacing ----------

class Time:
    """A clock that only moves when the breaker sleeps or the test says so."""
    def __init__(self):
        self.now, self.slept = 100.0, []

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


def test_calls_are_sent_at_least_the_interval_apart():
    t = Time()
    breaker = CircuitBreaker(min_interval_s=5, clock=t.clock, sleep=t.sleep)

    def model(prompt):
        t.now += 2                      # each call takes 2 s
        return "ok"
    guarded = breaker.guard(model, "plan")
    guarded("a")                        # the first call is sent at once
    assert t.slept == []
    guarded("b")                        # 2 s have passed since the first call was sent: wait 3 more
    assert t.slept == [3]
    t.now += 10
    guarded("c")                        # long enough ago: no wait
    assert t.slept == [3] and breaker.waited_s == 3 and breaker.sent == 3


def test_without_an_interval_nothing_waits():
    t = Time()
    guarded = CircuitBreaker(clock=t.clock, sleep=t.sleep).guard(lambda p: "ok", "plan")
    guarded("a"), guarded("b")
    assert t.slept == []


def test_a_call_refused_by_the_budget_does_not_wait():
    t = Time()
    breaker = CircuitBreaker(max_calls=1, min_interval_s=5, clock=t.clock, sleep=t.sleep)
    guarded = breaker.guard(lambda p: "ok", "plan")
    guarded("a")
    with pytest.raises(Exception, match="call_budget"):
        guarded("b")
    assert t.slept == [] and breaker.sent == 1 and breaker.blocked == 1


def test_a_paced_run_scores_the_same(con):
    t = Time()
    m = Model()
    report = run(m, con, n=2, breaker=CircuitBreaker(min_interval_s=5, clock=t.clock, sleep=t.sleep))
    assert m.calls == Q1 + [("plan", 2), ("answer", 2), ("judge", 2)] and report["stopped"] is None
    assert t.slept == [5] * 5           # six calls that take no time: five waits


# ---------- the day's ledger ----------

def test_the_ledger_adds_up_per_day_and_account(tmp_path):
    ledger = Ledger(tmp_path / "sub" / "calls.json")   # the folder is created
    assert ledger.used("vertex:p") == 0
    assert ledger.add("vertex:p", 40, day="2026-12-11") == 40
    assert ledger.add("vertex:p", 2, day="2026-12-11") == 42
    ledger.add("openai", 7, day="2026-12-11")
    ledger.add("vertex:p", 5, day="2026-12-12")
    assert json.loads(ledger.path.read_text()) == {"2026-12-11": {"vertex:p": 42, "openai": 7},
                                                   "2026-12-12": {"vertex:p": 5}}
    assert ledger.used("vertex:p", day="2026-12-11") == 42 and ledger.used("vertex:p", day="2026-12-13") == 0


def test_the_ledger_keeps_a_week_and_survives_a_broken_file(tmp_path):
    ledger = Ledger(tmp_path / "calls.json")
    for day in range(1, KEEP_DAYS + 4):
        ledger.add("a", 1, day=f"2026-12-{day:02d}")
    assert sorted(json.loads(ledger.path.read_text())) == [f"2026-12-{d:02d}" for d in range(4, KEEP_DAYS + 4)]
    ledger.path.write_text("not json")
    assert ledger.used("a") == 0 and ledger.add("a", 3) == 3


def test_the_account_is_the_provider_and_on_vertex_the_project(monkeypatch):
    assert account("vertex") == "vertex" and account("openai") == "openai"
    monkeypatch.setenv("GCP_PROJECT", "my-project")
    assert account("vertex") == "vertex:my-project" and account("gemini") == "gemini"


# ---------- the limits of a run ----------

def test_a_real_model_gets_the_default_limits(monkeypatch):
    monkeypatch.delenv("FOMO_EVAL_MIN_INTERVAL_S")      # conftest turns the pause off for the other tests
    limits = RunLimits.for_run("vertex")
    assert (limits.max_calls, limits.min_interval_s, limits.daily_cap) == (
        DEFAULT_MAX_CALLS, DEFAULT_MIN_INTERVAL_S, DEFAULT_DAILY_CALLS)
    assert not limits.exhausted
    assert limits.describe() == ("model call limits: 300 per run, 5 s between calls, "
                                 "300 per day for vertex (0 used before this run)")


def test_the_fake_llm_has_no_limits_and_no_ledger(tmp_path, monkeypatch):
    monkeypatch.delenv("FOMO_EVAL_MIN_INTERVAL_S")
    limits = RunLimits.for_run("fake")
    assert (limits.max_calls, limits.min_interval_s, limits.daily_cap, limits.ledger) == (None, 0.0, 0, None)
    limits.record(50)
    assert not (tmp_path / "llm_calls.json").exists() and limits.describe() == "model call limits: none"
    assert RunLimits.for_run("fake", max_calls=5).max_calls == 5     # a flag still applies


def test_flags_win_over_the_environment_and_zero_turns_a_limit_off(monkeypatch):
    monkeypatch.setenv("FOMO_EVAL_MAX_CALLS", "50")
    monkeypatch.setenv("FOMO_EVAL_MIN_INTERVAL_S", "1.5")
    monkeypatch.setenv("FOMO_EVAL_DAILY_CALLS", "0")
    limits = RunLimits.for_run("vertex")
    assert (limits.max_calls, limits.min_interval_s, limits.daily_cap, limits.ledger) == (50, 1.5, 0, None)
    limits = RunLimits.for_run("vertex", max_calls=20, min_interval_s=0)
    assert (limits.max_calls, limits.min_interval_s) == (20, 0)
    monkeypatch.setenv("FOMO_EVAL_MAX_CALLS", "0")
    limits = RunLimits.for_run("vertex")
    assert limits.max_calls is None and limits.describe() == (
        "model call limits: no cap per run, 1.5 s between calls, no cap per day")
    monkeypatch.setenv("FOMO_EVAL_MAX_CALLS", "lots")
    with pytest.raises(ValueError, match="FOMO_EVAL_MAX_CALLS"):
        RunLimits.for_run("vertex")


def test_what_is_left_of_the_day_caps_the_run(monkeypatch):
    monkeypatch.setenv("FOMO_EVAL_DAILY_CALLS", "100")
    Ledger().add("vertex", 70)
    limits = RunLimits.for_run("vertex")                 # the run cap is 300, but only 30 calls are left today
    assert (limits.max_calls, limits.used_today, limits.capped_by_day, limits.exhausted) == (30, 70, True, False)
    limits.record(30)
    after = RunLimits.for_run("vertex")
    assert (after.max_calls, after.used_today, after.exhausted) == (0, 100, True)
    assert RunLimits.for_run("openai").max_calls == 100  # another account has its own count


def test_a_smaller_run_cap_is_not_the_days_doing(monkeypatch):
    monkeypatch.setenv("FOMO_EVAL_DAILY_CALLS", "100")
    Ledger().add("vertex", 70)
    limits = RunLimits.for_run("vertex", max_calls=10)   # 30 are left today; the run may send 10
    assert (limits.max_calls, limits.capped_by_day) == (10, False)


# ---------- the command ----------

@pytest.fixture
def cli_run(con, tmp_path, monkeypatch, capsys):
    """`agent evaluate --agent workflow --judge` on bench(4), every model of the run being `model`."""
    path = tmp_path / "bench.json"
    path.write_text(json.dumps(bench(4)))
    monkeypatch.setattr(ev.sqlguard, "connect_readonly", lambda *a, **k: con)
    monkeypatch.setattr(ev, "RESULTS", tmp_path / "results")
    monkeypatch.setattr(ev, "get_retriever", lambda: None)
    monkeypatch.setattr(ev, "get_answer_llm", lambda: None)

    def go(model, *extra):
        monkeypatch.setattr(ev, "get_llm", lambda: model)
        out = tmp_path / "report.json"
        out.unlink(missing_ok=True)
        code = cli.main(["evaluate", "--bench", str(path), "--agent", "workflow", "--judge",
                         "--report-out", str(out), *extra])
        return code, json.loads(out.read_text()) if out.exists() else None, capsys.readouterr().out
    return go


def test_a_run_is_counted_against_the_day_and_the_report_says_so(cli_run):
    code, report, printed = cli_run(Model())
    assert code == 0 and report["model_calls"]["sent"] == 12
    assert report["run_limits"] == {"max_llm_calls": 300, "min_interval_s": 0.0, "daily_calls": 300,
                                    "account": "vertex", "used_today_before": 0, "used_today_after": 12}
    assert "model call limits: 300 per run, no pause between calls, 300 per day for vertex (0 used" in printed
    assert Ledger().used("vertex") == 12
    _, report, _ = cli_run(Model())
    assert report["run_limits"]["used_today_before"] == 12 and Ledger().used("vertex") == 24


def test_without_a_ledger_setting_the_count_is_kept_next_to_the_reports(cli_run, tmp_path, monkeypatch):
    monkeypatch.delenv("FOMO_EVAL_LEDGER")
    assert cli_run(Model(), "--limit", "1")[0] == 0
    assert json.loads((tmp_path / "results" / ".llm_calls").read_text()) == {today(): {"vertex": 3}}


def test_the_days_budget_stops_a_run_and_then_no_run_starts(cli_run, monkeypatch):
    monkeypatch.setenv("FOMO_EVAL_DAILY_CALLS", "16")
    assert cli_run(Model())[0] == 0                                    # 12 calls
    m = Model()
    code, report, printed = cli_run(m)                                 # 4 calls are left
    assert code == EXIT_MODEL_FAILURE and len(m.calls) == 4
    assert report["stopped"]["reason"] == "call_budget" and [it["id"] for it in report["items"]] == ["q1"]
    assert report["stopped"]["error"] == "the budget of 16 model calls per day is used up (12 were used before this run)"
    assert Ledger().used("vertex") == 16
    m = Model()
    code, report, printed = cli_run(m)                                 # nothing is left
    assert code == EXIT_MODEL_FAILURE and m.calls == [] and report is None
    assert "Not started: the budget of 16 model calls per day is used up (16 calls today)" in printed


def test_calls_are_counted_when_the_run_ends_with_an_exception(cli_run, monkeypatch):
    def interrupted(*args, breaker, **kwargs):
        breaker.guard(lambda p: "ok", "plan")("a prompt")
        raise KeyboardInterrupt
    monkeypatch.setattr(ev, "evaluate", interrupted)
    with pytest.raises(KeyboardInterrupt):
        cli_run(Model())
    assert Ledger().used("vertex") == 1


def test_the_command_takes_the_pause(cli_run, monkeypatch):
    waits = []
    monkeypatch.setattr("agent.circuit.time.sleep", waits.append)   # the run does not really wait
    code, report, printed = cli_run(Model(), "--min-interval", "30", "--limit", "1")
    assert code == 0 and report["run_limits"]["min_interval_s"] == 30.0 and "30 s between calls" in printed
    assert len(waits) == 2 and all(29 < w <= 30 for w in waits)        # three calls: two waits
    with pytest.raises(SystemExit):
        cli_run(Model(), "--min-interval", "-1")
