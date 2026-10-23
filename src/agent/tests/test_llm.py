"""Offline tests for the Vertex AI request that agent.llm builds (no network, no credentials)."""
from google import genai

from agent import llm


class FakeClient:
    """Stands in for genai.Client and records what would be sent to Vertex AI."""

    calls = []

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.models = self

    def generate_content(self, **kwargs):
        FakeClient.calls.append((self.kwargs, kwargs))
        return type("Response", (), {"text": '{"behavior": "refuse"}'})()


def run_complete(monkeypatch, **env):
    """Call llm.complete against FakeClient with only the given LLM env vars set."""
    FakeClient.calls = []
    monkeypatch.setattr(genai, "Client", FakeClient)
    monkeypatch.setenv("GCP_PROJECT", "test-project")
    for name in ("GCP_LOCATION", "LLM_MODEL"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    assert llm.complete("hi") == '{"behavior": "refuse"}'
    return FakeClient.calls[0]


def test_defaults_are_gemini_3_8_flash_on_global(monkeypatch):
    client, request = run_complete(monkeypatch)
    assert client == {"vertexai": True, "project": "test-project", "location": "global",
                      "http_options": {"timeout": 45_000}}
    assert request["model"] == "gemini-3.8-flash"


def test_model_and_location_come_from_env(monkeypatch):
    client, request = run_complete(monkeypatch, GCP_LOCATION="us", LLM_MODEL="other-model")
    assert client["location"] == "us" and request["model"] == "other-model"


def test_json_mode_without_sampling_params(monkeypatch):
    _, request = run_complete(monkeypatch)
    # Gemini 3.x ignores temperature/top_p/top_k; the baseline parser relies on JSON mode
    assert request["config"] == {"response_mime_type": "application/json"}
