"""Provider selection in agent.llm (FOMO_LLM) and a regression test for the SDK closing its
connection when the Client object is garbage-collected. No network, no credentials."""
import json

import pytest
from google import genai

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
    assert seen == [{"api_key": "k"}]


def test_missing_project_says_what_to_do(monkeypatch):
    monkeypatch.delenv("GCP_PROJECT", raising=False)
    with pytest.raises(RuntimeError, match="FOMO_LLM=gemini or FOMO_LLM=fake"):
        llm.complete("hi")


def test_fake_provider_needs_nothing():
    out = json.loads(llm.get_llm("fake")("TASK: plan\nQuestion: Which repos have the most stars?\n"))
    assert out["behavior"] == "answer"


def test_unknown_provider_is_rejected():
    with pytest.raises(ValueError, match="vertex | gemini | fake"):
        llm.get_llm("openai")
