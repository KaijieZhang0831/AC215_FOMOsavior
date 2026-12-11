"""Request limits for POST /ask: the sliding windows (with a clock the test moves), which address counts as
the client, and the API's 429. Everything runs offline with the fake LLM."""
import logging

import pytest
from fastapi.testclient import TestClient

from agent.api import create_app
from agent.llm import get_llm
from agent.ratelimit import DAY, DEFAULTS, MAX_CLIENTS, MINUTE, RateLimiter, Refusal
from agent.retrieval import FakeRetriever


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock():
    return Clock()


# ---- the windows ----

def test_a_client_gets_its_quota_per_minute_and_the_window_slides(clock):
    limiter = RateLimiter(per_client=2, clock=clock)
    assert limiter.check("a") is None
    clock.now += 20
    assert limiter.check("a") is None
    clock.now += 10
    assert limiter.check("a") == Refusal("client", 30)   # the first request leaves the window in 30 s
    assert limiter.check("b") is None                     # another client has its own quota
    clock.now += 30
    assert limiter.check("a") is None                     # one slot is free again, not the whole quota
    assert limiter.check("a") == Refusal("client", 20)


def test_the_global_limit_counts_every_client(clock):
    limiter = RateLimiter(per_client=5, per_minute=3, clock=clock)
    assert [limiter.check(c) for c in "abc"] == [None, None, None]
    assert limiter.check("d") == Refusal("global", 60)
    clock.now += MINUTE
    assert limiter.check("d") is None


def test_the_daily_cap_outlasts_the_minute_windows(clock):
    limiter = RateLimiter(per_day=2, clock=clock)
    assert limiter.check("a") is None
    clock.now += 3600
    assert limiter.check("b") is None
    clock.now += 3600
    refused = limiter.check("c")
    assert refused == Refusal("daily", int(DAY) - 7200)
    assert "today" in refused.message and "22 hours" in refused.message
    clock.now += DAY - 7200
    assert limiter.check("c") is None


def test_a_refused_request_is_not_counted(clock):
    limiter = RateLimiter(per_client=1, per_minute=2, clock=clock)
    assert limiter.check("a") is None
    for _ in range(5):                                    # a keeps trying: refused by its own limit ...
        assert limiter.check("a").limit == "client"
    assert limiter.check("b") is None                     # ... without using up the global quota
    assert limiter.check("c").limit == "global"


def test_zero_turns_a_limit_off(clock):
    assert not RateLimiter(clock=clock).enabled
    limiter = RateLimiter(per_client=0, per_minute=0, per_day=3, clock=clock)
    assert [limiter.check("a") for _ in range(3)] == [None] * 3 and limiter.check("a").limit == "daily"
    assert limiter.describe() == "per client off/min, all clients off/min, all clients 3/day"


def test_idle_clients_are_forgotten(clock):
    limiter = RateLimiter(per_client=1, clock=clock)
    for i in range(MAX_CLIENTS):
        limiter.check(f"old{i}")
    clock.now += MINUTE
    limiter.check("new")
    assert set(limiter._clients) == {"new"}


def test_the_messages_say_how_long_to_wait():
    assert "42 seconds" in Refusal("client", 42).message
    assert "5 minutes" in Refusal("global", 300).message
    assert Refusal("daily", 7200).detail() == {
        "error": "rate_limited", "limit": "daily", "retry_after_s": 7200,
        "message": "The demo has reached its question limit for today. Please try again in 2 hours."}


# ---- configuration ----

def test_defaults_protect_a_real_model_and_are_off_without_one(monkeypatch):
    real, fake = RateLimiter.from_env(real_llm=True), RateLimiter.from_env(real_llm=False)
    assert (real.per_client, real.per_minute, real.per_day) == tuple(DEFAULTS.values())
    assert not fake.enabled
    monkeypatch.setenv("FOMO_RATE_PER_CLIENT", "3")
    monkeypatch.setenv("FOMO_DAILY_CAP", "0")
    real, fake = RateLimiter.from_env(real_llm=True), RateLimiter.from_env(real_llm=False)
    assert (real.per_client, real.per_minute, real.per_day) == (3, DEFAULTS["FOMO_RATE_GLOBAL"], 0)
    assert (fake.per_client, fake.per_minute, fake.per_day) == (3, 0, 0)   # a set value applies in demo mode too


def test_a_limit_that_is_not_a_number_stops_the_start(monkeypatch):
    monkeypatch.setenv("FOMO_RATE_GLOBAL", "many")
    with pytest.raises(ValueError, match="FOMO_RATE_GLOBAL"):
        RateLimiter.from_env()


# ---- the API ----

class CountingLLM:
    """The fake LLM, counting its calls."""
    def __init__(self):
        self.calls, self._llm = 0, get_llm("fake")

    def __call__(self, prompt: str) -> str:
        self.calls += 1
        return self._llm(prompt)


QUESTION = {"question": "Which repos have the most stars?"}


def test_the_api_answers_429_over_the_limit_and_does_not_call_the_llm(db_path, caplog):
    llm = CountingLLM()
    client = TestClient(create_app(db_path=db_path, llm=llm, retriever=FakeRetriever(),
                                   limiter=RateLimiter(per_client=2)))
    assert [client.post("/ask", json=QUESTION).status_code for _ in range(2)] == [200, 200]
    calls = llm.calls
    assert calls > 0
    with caplog.at_level(logging.WARNING, logger="agent.api"):
        r = client.post("/ask", json=QUESTION)
    assert r.status_code == 429 and llm.calls == calls
    detail = r.json()["detail"]
    assert detail["error"] == "rate_limited" and detail["limit"] == "client"
    assert 1 <= detail["retry_after_s"] <= 60 and r.headers["retry-after"] == str(detail["retry_after_s"])
    assert "try again" in detail["message"]
    entry = [rec.fields for rec in caplog.records if getattr(rec, "fields", {}).get("event") == "rate_limited"]
    assert entry == [{"event": "rate_limited", "limit": "client", "retry_after_s": detail["retry_after_s"]}]


def test_the_limit_is_on_ask_only_and_the_refusal_has_cors_headers(db_path):
    client = TestClient(create_app(db_path=db_path, llm=get_llm("fake"), retriever=FakeRetriever(),
                                   limiter=RateLimiter(per_client=1)))
    first = client.post("/ask", json=QUESTION).json()
    r = client.post("/ask", json=QUESTION, headers={"Origin": "http://localhost:3000"})
    assert r.status_code == 429 and r.headers.get("access-control-allow-origin") in ("*", "http://localhost:3000")
    assert all(client.get("/health").status_code == 200 for _ in range(5))      # probes are never limited
    assert client.delete(f"/sessions/{first['session_id']}").status_code == 200
    assert "429" in client.get("/openapi.json").json()["paths"]["/ask"]["post"]["responses"]   # shown at /docs


def test_an_invalid_question_does_not_use_up_the_quota(db_path):
    client = TestClient(create_app(db_path=db_path, llm=get_llm("fake"), retriever=FakeRetriever(),
                                   limiter=RateLimiter(per_client=1)))
    assert client.post("/ask", json={"question": ""}).status_code == 422
    assert client.post("/ask", json=QUESTION).status_code == 200


def test_an_injected_or_fake_llm_has_no_default_limits(db_path, monkeypatch):
    client = TestClient(create_app(db_path=db_path, llm=get_llm("fake"), retriever=FakeRetriever()))
    assert {client.post("/ask", json=QUESTION).status_code for _ in range(DEFAULTS["FOMO_RATE_PER_CLIENT"] + 2)} == {200}
    monkeypatch.setenv("FOMO_LLM", "fake")
    monkeypatch.setenv("FOMO_RETRIEVER", "fake")
    monkeypatch.setenv("FOMO_RATE_PER_CLIENT", "1")       # ... but a limit set in the environment applies
    client = TestClient(create_app(db_path=db_path))
    assert [client.post("/ask", json=QUESTION).status_code for _ in range(2)] == [200, 429]


def test_a_real_provider_from_the_environment_gets_the_default_limits(db_path, monkeypatch, caplog):
    monkeypatch.setenv("FOMO_LLM", "gemini")              # no key and no request: only the configuration is read
    with caplog.at_level(logging.INFO, logger="agent.api"):
        create_app(db_path=db_path, retriever=FakeRetriever())
    assert "request limits for /ask: per client 10/min, all clients 30/min, all clients 200/day" in caplog.text


# ---- who the client is ----

def ask_as(client: TestClient, forwarded: str | None) -> int:
    headers = {"X-Forwarded-For": forwarded} if forwarded else {}
    return client.post("/ask", json=QUESTION, headers=headers).status_code


def test_without_trusted_proxies_the_forwarded_header_is_ignored(db_path):
    client = TestClient(create_app(db_path=db_path, llm=get_llm("fake"), retriever=FakeRetriever(),
                                   limiter=RateLimiter(per_client=1)))
    assert ask_as(client, "1.1.1.1") == 200
    assert ask_as(client, "2.2.2.2") == 429               # same socket peer, so the same client


def test_with_trusted_proxies_the_client_is_counted_from_the_right(db_path, monkeypatch):
    monkeypatch.setenv("FOMO_FORWARDED_HOPS", "2")        # e.g. a load balancer that appends "client, balancer"
    client = TestClient(create_app(db_path=db_path, llm=get_llm("fake"), retriever=FakeRetriever(),
                                   limiter=RateLimiter(per_client=1)))
    assert ask_as(client, "1.1.1.1, 10.0.0.1") == 200
    assert ask_as(client, "2.2.2.2, 10.0.0.1") == 200     # another caller
    assert ask_as(client, "9.9.9.9, 1.1.1.1, 10.0.0.1") == 429   # a made-up entry on the left changes nothing
    assert ask_as(client, None) == 200                    # no header: the socket peer
    assert ask_as(client, "3.3.3.3") == 429               # a header shorter than the hops: the socket peer again
