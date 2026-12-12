"""The serving path stops calling the model after the provider refuses with a 403 (api.py, circuit.py).
No network and no credentials: the model is the offline fake, made to fail on demand."""
import pytest
from fastapi.testclient import TestClient

from agent import api as api_mod, llm as llm_mod
from agent.api import STOPPED_ANSWER, create_app
from agent.llm import get_llm
from agent.retrieval import FakeRetriever

QUESTION = {"question": "Which repos have the most stars?"}
POLICY_TEXT = "Request rejected in accordance with our terms of use and policies."


class Refusal(Exception):
    """Shaped like google.genai.errors.APIError: an int .code and a .message (circuit.classify reads these)."""

    def __init__(self, code: int, message: str):
        super().__init__(f"{code} {message}")
        self.code, self.message = code, message


class Model:
    """The fake LLM, counting calls; raises `error` on every call while it is set."""

    def __init__(self, error: Exception | None = None):
        self.fake, self.error, self.calls = get_llm("fake"), error, 0

    def __call__(self, prompt: str) -> str:
        self.calls += 1
        if self.error is not None:
            raise self.error
        return self.fake(prompt)


def app_with(model, db_path) -> TestClient:
    return TestClient(create_app(db_path=db_path, llm=model, retriever=FakeRetriever()))


def test_a_policy_refusal_stops_every_later_model_call(db_path):
    model = Model(Refusal(403, POLICY_TEXT))
    client = app_with(model, db_path)
    assert client.get("/health").json()["model_stopped"] is None

    first = client.post("/ask", json=QUESTION).json()
    assert first["behavior"] == "error" and model.calls == 1   # a 403 is not retried within the question

    model.error = None   # even a provider that would answer again is not asked
    for _ in range(3):
        later = client.post("/ask", json=QUESTION)
        assert later.status_code == 200
        body = later.json()
        assert body["behavior"] == "error" and body["answer"] == STOPPED_ANSWER
        assert body["error"].startswith("model stopped after policy_restriction at the plan step")
    assert model.calls == 1

    health = client.get("/health")
    assert health.status_code == 200   # a liveness probe must not restart the pod and close the breaker
    assert health.json()["model_stopped"]["reason"] == "policy_restriction"


def test_any_403_stops_it(db_path):
    model = Model(Refusal(403, "Permission 'aiplatform.endpoints.predict' denied"))
    client = app_with(model, db_path)
    client.post("/ask", json=QUESTION)
    assert client.get("/health").json()["model_stopped"]["reason"] == "permission_denied"
    assert client.post("/ask", json=QUESTION).json()["answer"] == STOPPED_ANSWER and model.calls == 1


@pytest.mark.parametrize("code", [429, 503])
def test_quota_and_outages_do_not_stop_it(db_path, code):
    model = Model(Refusal(code, "try again later"))
    client = app_with(model, db_path)
    assert client.post("/ask", json=QUESTION).json()["behavior"] == "error"
    model.error = None
    assert client.post("/ask", json=QUESTION).json()["behavior"] == "answer"   # the next question is answered
    assert client.get("/health").json()["model_stopped"] is None
    assert model.calls == 3   # the failed call, then plan and answer of the second question


def test_a_refused_answer_step_stops_it_too(db_path, monkeypatch):
    """The tuned answer model (LLM_ANSWER_MODEL) sits behind the same breaker as the planning model."""
    plan, answer = Model(), Model(Refusal(403, POLICY_TEXT))
    monkeypatch.setattr(llm_mod, "get_llm", lambda provider=None: plan)
    monkeypatch.setattr(llm_mod, "get_answer_llm", lambda provider=None: answer)
    client = TestClient(create_app(db_path=db_path, retriever=FakeRetriever(),
                                   limiter=api_mod.RateLimiter.from_env(real_llm=False)))
    first = client.post("/ask", json=QUESTION).json()
    assert first["behavior"] == "answer"   # the answer step falls back to writing out the rows
    assert answer.calls == 1 and client.get("/health").json()["model_stopped"]["step"] == "answer"
    plan_calls = plan.calls
    assert client.post("/ask", json=QUESTION).json()["answer"] == STOPPED_ANSWER
    assert plan.calls == plan_calls and answer.calls == 1


def test_a_stopped_service_uses_no_request_quota(db_path):
    """The stop is checked before the limits: once stopped, questions are answered with the stop, never a 429."""
    model = Model(Refusal(403, POLICY_TEXT))
    limiter = api_mod.RateLimiter.from_env(real_llm=True)
    client = TestClient(create_app(db_path=db_path, llm=model, retriever=FakeRetriever(), limiter=limiter))
    client.post("/ask", json=QUESTION)
    statuses = {client.post("/ask", json=QUESTION).status_code for _ in range(30)}
    assert statuses == {200}


def test_a_new_process_starts_with_the_model_allowed(db_path):
    """The stop lives in the process: a restart of the pod (or a new app) closes it again."""
    model = Model(Refusal(403, POLICY_TEXT))
    app_with(model, db_path).post("/ask", json=QUESTION)
    model.error = None
    assert app_with(model, db_path).post("/ask", json=QUESTION).json()["behavior"] == "answer"
