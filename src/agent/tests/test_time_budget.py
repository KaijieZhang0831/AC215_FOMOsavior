"""One question's time budget and the retry rules (agent/llm.py, workflow.run). A stand-in for the Vertex client
runs on a fake clock, so a call that uses its whole 45 s deadline takes no real time. No network, no credentials."""
import json

import pytest
from google import genai
from google.genai import errors

from agent import circuit, fastpath, llm
from agent.retrieval import FakeRetriever
from agent.workflow import run

PLANNED = "Which Rust databases have the most stars?"                       # goes to the planner
ROUTED = "How many repositories are tracked in the rust-database area?"    # a fixed query (fastpath.py)
GOOD = {"behavior": "answer", "sql": "SELECT repo_name, stars_total FROM repos ORDER BY 2 DESC", "definition": "d",
        "message": "", "context_ids": []}
BAD = {**GOOD, "sql": "SELECT no_such_column FROM repos"}


def deadline_exceeded():
    return errors.ServerError(504, {"error": {"code": 504, "message": "Deadline expired before operation could "
                                              "complete.", "status": "DEADLINE_EXCEEDED"}})


def overloaded():
    return errors.ServerError(503, {"error": {"code": 503, "message": "The model is overloaded.", "status": "UNAVAILABLE"}})


def quota():
    return errors.ClientError(429, {"error": {"code": 429, "message": "Resource exhausted.", "status": "RESOURCE_EXHAUSTED"}})


def policy():
    return errors.ClientError(403, {"error": {"code": 403, "message": "Request rejected in accordance with our terms "
                                              "of use.", "status": "PERMISSION_DENIED"}})


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


class Vertex:
    """Stands in for genai.Client. Each try records its timeout and prompt, then plays the next (seconds, outcome)
    of the script on the fake clock: a reply (dict or str), an exception, or "deadline" (the model is still
    thinking when the try's whole timeout is up: Vertex answers 504 DEADLINE_EXCEEDED)."""

    def __init__(self, clock, script):
        self.clock, self.script, self.timeouts, self.prompts = clock, list(script), [], []

    def __call__(self, **kwargs):
        timeout_s, vertex = kwargs["http_options"]["timeout"] / 1000, self

        class Models:
            def generate_content(self, model, contents, config):
                vertex.timeouts.append(timeout_s)
                vertex.prompts.append(contents.split("\n")[0])
                seconds, outcome = vertex.script.pop(0)
                if outcome == "deadline":
                    vertex.clock.t += timeout_s
                    raise deadline_exceeded()
                vertex.clock.t += seconds
                if isinstance(outcome, Exception):
                    raise outcome
                return type("Response", (), {"text": outcome if isinstance(outcome, str) else json.dumps(outcome)})()
        return type("Client", (), {"models": Models()})()


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(llm, "_clock", c)
    monkeypatch.setattr(llm.time, "sleep", c.sleep)
    return c


@pytest.fixture
def vertex(monkeypatch, clock):
    def install(*script):
        v = Vertex(clock, script)
        monkeypatch.setattr(genai, "Client", v)
        monkeypatch.setenv("GCP_PROJECT", "p")
        return v
    return install


# ---------- one model call ----------

def test_a_deadline_exceeded_504_is_not_tried_again(vertex, clock):
    v, start = vertex((0, "deadline")), clock.t
    with pytest.raises(errors.ServerError) as e:
        llm.complete("TASK: plan")
    assert e.value.code == 504 and v.timeouts == [45]
    assert clock.t - start == 45            # was 3 tries of 45 s plus 1 s and 2 s of waiting: 138 s


def test_outside_a_budget_every_try_gets_timeout_s(vertex):
    v = vertex((0, "{}"))
    llm.complete("x")
    assert v.timeouts == [llm.TIMEOUT_S]


def test_transient_errors_are_retried_with_what_is_left_of_the_budget(vertex):
    v = vertex((3, overloaded()), (3, overloaded()), (3, overloaded()))
    with llm.time_budget(20), pytest.raises(errors.ServerError):
        llm.complete("x")
    assert v.timeouts == [20, 16, 11]       # 20 s left; 3 s try and 1 s wait; 3 s try and 2 s wait


def test_no_retry_when_the_wait_and_another_try_do_not_fit(vertex):
    v = vertex((15, overloaded()), (0, "{}"))
    with llm.time_budget(20), pytest.raises(errors.ServerError):
        llm.complete("x")
    assert len(v.timeouts) == 1             # 5 s left: 1 s of waiting would leave less than MIN_CALL_S


def test_a_429_is_still_retried_but_never_past_the_budget(vertex):
    v = vertex((0, quota()), (0, '{"ok": true}'))
    with llm.time_budget(20):
        assert llm.complete("x") == '{"ok": true}'
    assert len(v.timeouts) == 2
    v = vertex((16, quota()))
    with llm.time_budget(20), pytest.raises(errors.ClientError):
        llm.complete("x")                   # the quota error is reported, not waited out
    assert len(v.timeouts) == 1


def test_a_403_is_raised_at_once_and_still_opens_the_breaker(vertex):
    v = vertex((0, policy()))
    with llm.time_budget(20), pytest.raises(errors.ClientError) as e:
        llm.complete("x")
    assert len(v.timeouts) == 1 and circuit.classify(e.value) == "policy_restriction"


def test_no_call_is_sent_with_less_than_min_call_s_left(vertex, clock):
    v = vertex()
    with llm.time_budget(20):
        clock.t += 20 - llm.MIN_CALL_S + 1
        with pytest.raises(llm.BudgetExhausted) as e:
            llm.complete("x")
    assert v.timeouts == []
    assert circuit.classify(e.value) == "timeout"   # not an access refusal: the breaker stays closed


def test_the_offline_fake_keeps_to_the_budget_too(clock):
    with llm.time_budget(20):
        clock.t += 19
        with pytest.raises(llm.BudgetExhausted):
            llm.complete("TASK: plan\nQuestion: x\n", provider="fake")


# ---------- one question (workflow.run with the real llm.complete) ----------

def model():
    return llm.get_llm("vertex")


def test_a_planner_past_its_deadline_fails_after_one_try(vertex, clock, con):
    v, start = vertex((0, "deadline")), clock.t
    r = run(PLANNED, con, llm=model())
    assert r.behavior == "error" and "504" in r.error and v.timeouts == [45]
    assert clock.t - start == 45


def test_every_model_call_of_a_question_ends_within_the_budget(vertex, clock, con):
    # the planner answers at 44 s with SQL that fails; the corrected query may take only the 31 s left
    v, start = vertex((44, BAD), (0, "deadline")), clock.t
    r = run(PLANNED, con, llm=model())
    assert r.behavior == "error" and v.timeouts == [45, 31] and clock.t - start == llm.REQUEST_BUDGET_S
    # the planner answers at 44 s; the answer step may take only the 31 s left, uses them up, and the rows are
    # written out instead
    v, start = vertex((44, GOOD), (0, "deadline")), clock.t
    r = run(PLANNED, con, llm=model())
    assert r.behavior == "answer" and r.error is None and v.timeouts == [45, 31]
    assert "504" in r.trace.answer_error and r.answer.startswith("The written answer could not be generated")
    assert clock.t - start == llm.REQUEST_BUDGET_S


def test_no_answer_call_is_sent_when_no_time_is_left(vertex, clock, con):
    class SlowRetriever(FakeRetriever):
        def retrieve(self, question, k):
            clock.t += 35                       # the retrieval service took 35 s
            return super().retrieve(question, k)
    v, start = vertex((40, GOOD)), clock.t
    r = run(PLANNED, con, llm=model(), retriever=SlowRetriever())
    assert v.timeouts == [40] and r.trace.llm_calls == 1     # the planner got the 40 s that were left
    assert r.behavior == "answer" and r.trace.answer_error.startswith("no model call sent: 0 s left of the 75 s")
    assert clock.t - start == llm.REQUEST_BUDGET_S


def test_a_routed_question_needs_one_call_and_survives_its_timeout(vertex, clock, con):
    v, start = vertex((0, "deadline")), clock.t
    r = run(ROUTED, con, llm=model())
    assert r.trace.route == "area_count" and v.prompts == ["TASK: answer"] and v.timeouts == [45]
    assert r.behavior == "answer" and r.answer.startswith(fastpath.HEAD) and "504" in r.trace.answer_error
    assert r.table.rows[0][0] == 4 and clock.t - start == 45      # the fake snapshot's rust-database tracks 4 repos
    v = vertex((2, {"answer": "4 repos"}))
    r = run(ROUTED, con, llm=model())
    assert r.answer == "4 repos" and v.prompts == ["TASK: answer"] and r.trace.answer_error is None


def test_without_a_budget_a_try_still_gets_timeout_s(vertex, con):
    v = vertex((0, "deadline"))
    r = run(PLANNED, con, llm=model(), budget_s=None)
    assert r.behavior == "error" and v.timeouts == [45]
