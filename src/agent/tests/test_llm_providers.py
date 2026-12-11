"""Provider selection in agent.llm (FOMO_LLM) and a regression test for the SDK closing its
connection when the Client object is garbage-collected. No network, no credentials."""
import json

import httpx
import pytest
from google import genai
from google.genai import errors

from agent import llm


class ClosingClient:
    """Like genai.Client: its HTTP connection (shared with .models) closes when the Client is deleted."""

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.models = Models()

    def __del__(self):
        self.models.closed = True


class Models:
    closed = False

    def generate_content(self, **kwargs):
        if self.closed:
            raise RuntimeError("Cannot send a request, as the client has been closed.")
        return type("Response", (), {"text": '{"ok": true}'})()


def test_client_stays_alive_during_the_request(monkeypatch):
    monkeypatch.setattr(genai, "Client", ClosingClient)
    monkeypatch.setenv("GCP_PROJECT", "p")
    assert llm.complete("hi") == '{"ok": true}'


def test_gemini_provider_uses_the_api_key(monkeypatch):
    seen = []
    monkeypatch.setattr(genai, "Client", lambda **kw: seen.append(kw) or ClosingClient(**kw))
    monkeypatch.setenv("FOMO_LLM", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    llm.complete("hi")
    assert seen == [{"api_key": "k", "http_options": {"timeout": 45_000}}]


class FlakyModels:
    """generate_content raises the given errors first, then answers."""

    def __init__(self, *errs):
        self.errs, self.calls = list(errs), 0

    def generate_content(self, **kwargs):
        self.calls += 1
        if self.errs:
            raise self.errs.pop(0)
        return type("Response", (), {"text": '{"ok": true}'})()


def flaky(monkeypatch, *errs):
    models = FlakyModels(*errs)
    monkeypatch.setattr(genai, "Client", lambda **kw: type("Client", (), {"models": models})())
    monkeypatch.setenv("GCP_PROJECT", "p")
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    return models


def overloaded():
    return errors.ServerError(503, {"error": {"code": 503, "message": "The model is overloaded.", "status": "UNAVAILABLE"}})


def test_transient_errors_are_retried_twice(monkeypatch):
    models = flaky(monkeypatch, overloaded(), overloaded())
    assert llm.complete("hi") == '{"ok": true}' and models.calls == 3
    models = flaky(monkeypatch, overloaded(), overloaded(), overloaded())
    with pytest.raises(errors.ServerError):
        llm.complete("hi")
    assert models.calls == 3


@pytest.mark.parametrize("err", [
    errors.ClientError(400, {"error": {"code": 400, "message": "bad request", "status": "INVALID_ARGUMENT"}}),
    httpx.ReadTimeout("The read operation timed out")], ids=["400", "timeout"])
def test_timeouts_and_other_errors_are_not_retried(monkeypatch, err):
    models = flaky(monkeypatch, err)
    with pytest.raises(type(err)):
        llm.complete("hi")
    assert models.calls == 1  # a retried timeout would add up to another TIMEOUT_S


def test_missing_project_says_what_to_do(monkeypatch):
    monkeypatch.delenv("GCP_PROJECT", raising=False)
    with pytest.raises(RuntimeError, match="FOMO_LLM=gemini or FOMO_LLM=fake"):
        llm.complete("hi")


def test_fake_provider_needs_nothing():
    out = json.loads(llm.get_llm("fake")("TASK: plan\nQuestion: Which repos have the most stars?\n"))
    assert out["behavior"] == "answer"


def test_unknown_provider_is_rejected():
    with pytest.raises(ValueError, match="vertex | gemini | openai | fake"):
        llm.get_llm("nope")


def test_answer_model_goes_to_its_own_endpoint_and_region(monkeypatch):
    seen = []
    configs = []

    class Recording(ClosingClient):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            seen.append(kwargs["location"])
            self.models.generate_content = lambda **kw: (seen.append(kw["model"]), configs.append(kw["config"]))                 and type("R", (), {"text": "{}"})()

    monkeypatch.setattr(genai, "Client", Recording)
    monkeypatch.setenv("GCP_PROJECT", "p")
    assert llm.get_answer_llm() is None and llm.models_label() == "gemini-3.8-flash"
    monkeypatch.setenv("LLM_ANSWER_MODEL", "projects/p/locations/us-central1/endpoints/1")
    monkeypatch.setenv("GCP_ANSWER_LOCATION", "us-central1")
    llm.get_answer_llm()("hi")
    llm.complete("hi")
    assert seen == ["us-central1", "projects/p/locations/us-central1/endpoints/1", "global", "gemini-3.8-flash"]
    assert llm.models_label().endswith("+ answer projects/p/locations/us-central1/endpoints/1")
    # a tuned endpoint answers with MINIMAL thinking (Vertex's advice for tuned Gemini 3); the other steps keep the default
    assert configs[0]["thinking_config"] == {"thinking_level": "MINIMAL"} and "thinking_config" not in configs[1]
