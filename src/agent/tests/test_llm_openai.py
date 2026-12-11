"""FOMO_LLM=openai (agent/llm.py): an OpenAI-compatible API as an alternative to Gemini. The default provider and
its tests are unchanged; these tests stand in for the OpenAI client, so no network and no key are needed."""
import httpx
import openai
import pytest

from agent import circuit, llm

REQUEST = httpx.Request("POST", "https://openrouter.ai/api/v1/chat/completions")


def status_error(cls, code: int, message: str):
    return cls(message, response=httpx.Response(code, request=REQUEST), body=None)


class FakeOpenAI:
    """Records the client's settings and each request; raises the given errors first, then answers."""

    def __init__(self, errs=(), text='{"ok": true}'):
        self.errs, self.text, self.clients, self.requests = list(errs), text, [], []
        self.chat = type("Chat", (), {"completions": self})()

    def __call__(self, **kwargs):          # stands in for openai.OpenAI(...)
        self.clients.append(kwargs)
        return self

    def create(self, **kwargs):
        self.requests.append(kwargs)
        if self.errs:
            raise self.errs.pop(0)
        message = type("Message", (), {"content": self.text})()
        return type("Response", (), {"choices": [type("Choice", (), {"message": message})()]})()


@pytest.fixture
def fake(monkeypatch):
    def install(*errs, text='{"ok": true}', **env):
        client = FakeOpenAI(errs, text)
        monkeypatch.setattr(openai, "OpenAI", client)
        monkeypatch.setattr(llm.time, "sleep", lambda s: None)
        for name, value in {"FOMO_LLM": "openai", "OPENAI_API_KEY": "k", "LLM_MODEL": "qwen/qwen3", **env}.items():
            monkeypatch.setenv(name, value)
        return client
    return install


def test_default_provider_is_still_vertex():
    assert llm.provider_name() == "vertex" and llm.model_name() == llm.DEFAULT_MODEL


def test_openai_provider_sends_one_chat_completion(fake):
    client = fake(OPENAI_BASE_URL="https://openrouter.ai/api/v1")
    assert llm.get_llm()("TASK: plan\nhi") == '{"ok": true}'
    assert client.clients == [{"api_key": "k", "base_url": "https://openrouter.ai/api/v1",
                               "timeout": llm.TIMEOUT_S, "max_retries": 0}]
    assert client.requests == [{"model": "qwen/qwen3", "messages": [{"role": "user", "content": "TASK: plan\nhi"}],
                                "response_format": {"type": "json_object"}}]


def test_plain_text_mode_and_default_base_url(fake):
    client = fake()
    llm.complete("hi", json_mode=False)
    assert client.clients[0]["base_url"] is None   # the SDK then uses OPENAI_BASE_URL or api.openai.com
    assert "response_format" not in client.requests[0]


def test_answer_model_uses_the_same_provider(fake):
    client = fake(LLM_ANSWER_MODEL="moonshotai/kimi-k2")
    llm.get_answer_llm()("TASK: answer")
    llm.get_llm()("TASK: plan")
    assert [r["model"] for r in client.requests] == ["moonshotai/kimi-k2", "qwen/qwen3"]
    assert llm.models_label() == "qwen/qwen3 + answer moonshotai/kimi-k2"


def test_empty_content_becomes_an_empty_string(fake):
    fake(text=None)
    assert llm.complete("hi") == ""


def test_missing_key_or_model_says_what_to_set(fake, monkeypatch):
    fake()
    monkeypatch.delenv("OPENAI_API_KEY")
    with pytest.raises(RuntimeError, match="OPENAI_API_KEY"):
        llm.complete("hi")
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    monkeypatch.delenv("LLM_MODEL")
    with pytest.raises(RuntimeError, match="LLM_MODEL"):
        llm.complete("hi")


def test_transient_errors_are_retried_twice(fake):
    busy = [status_error(openai.InternalServerError, 503, "overloaded") for _ in range(2)]
    client = fake(*busy, status_error(openai.RateLimitError, 429, "slow down"))
    with pytest.raises(openai.RateLimitError):
        llm.complete("hi")
    assert len(client.requests) == 3
    client = fake(status_error(openai.RateLimitError, 429, "slow down"))
    assert llm.complete("hi") == '{"ok": true}' and len(client.requests) == 2


def test_a_403_is_not_retried_and_opens_the_circuit_breaker(fake):
    client = fake(status_error(openai.PermissionDeniedError, 403, "Request rejected: violates our terms of use"))
    with pytest.raises(openai.PermissionDeniedError) as e:
        llm.complete("hi")
    assert len(client.requests) == 1
    assert circuit.classify(e.value) == "policy_restriction"


@pytest.mark.parametrize("err, kind", [
    (status_error(openai.PermissionDeniedError, 403, "no access to this model"), "permission_denied"),
    (status_error(openai.RateLimitError, 429, "slow down"), "quota"),
    (status_error(openai.InternalServerError, 503, "overloaded"), "unavailable"),
    (status_error(openai.BadRequestError, 400, "bad request"), "other"),
    (openai.APITimeoutError(request=REQUEST), "timeout"),
], ids=["403", "429", "503", "400", "timeout"])
def test_circuit_breaker_reads_openai_errors(err, kind):
    assert circuit.classify(err) == kind
