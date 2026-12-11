"""Request limits for POST /ask.

Every question costs several LLM calls, so the API caps how many it accepts:

  FOMO_RATE_PER_CLIENT   questions per client address per minute     default 10
  FOMO_RATE_GLOBAL       questions from all clients per minute       default 30
  FOMO_DAILY_CAP         questions from all clients per 24 hours     default 200

0 turns a limit off. The defaults apply when the API talks to a real model; with FOMO_LLM=fake
(demo mode) they are 0, because nothing is called, and a value set in the environment still applies.
A request over a limit gets HTTP 429 with a Retry-After header before the agent runs, so it costs
no LLM call and is not counted.

Who the client is: behind a proxy the socket peer is the proxy, and the caller's address is in the
X-Forwarded-For header. A caller can put anything at the left of that header, but each trusted proxy
appends the address it saw, so the entry to trust is counted from the right:

  FOMO_FORWARDED_HOPS    trusted proxies in front of the API         default 0 (use the socket peer)

With 0 behind a proxy, every caller looks like one client; that is stricter, never looser.

The counts are sliding windows in this process's memory. Each replica counts on its own, so with N
replicas the global limits are up to N times the configured values, and a restart resets them.
"""
from __future__ import annotations

import math
import os
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass

from fastapi import Request

MINUTE, DAY = 60.0, 24 * 3600.0
DEFAULTS = {"FOMO_RATE_PER_CLIENT": 10, "FOMO_RATE_GLOBAL": 30, "FOMO_DAILY_CAP": 200}
MAX_CLIENTS = 10_000   # addresses remembered at once; idle ones are dropped first

MESSAGES = {
    "client": "You are asking faster than this demo allows. Please try again in {wait}.",
    "global": "The demo is getting a lot of questions right now. Please try again in {wait}.",
    "daily": "The demo has reached its question limit for today. Please try again in {wait}.",
}


@dataclass(frozen=True)
class Refusal:
    limit: str            # "client" | "global" | "daily"
    retry_after_s: int    # seconds until one more request fits

    @property
    def message(self) -> str:
        return MESSAGES[self.limit].format(wait=_wait(self.retry_after_s))

    def detail(self) -> dict:
        """The body of the 429 response (under "detail", as FastAPI writes errors)."""
        return {"error": "rate_limited", "limit": self.limit, "retry_after_s": self.retry_after_s,
                "message": self.message}


def _wait(seconds: int) -> str:
    if seconds < 90:
        return f"{seconds} seconds"
    if seconds < 90 * 60:
        return f"{round(seconds / 60)} minutes"
    return f"{round(seconds / 3600)} hours"


class RateLimiter:
    """Sliding-window limits. check() is safe to call from several threads (FastAPI's thread pool)."""

    def __init__(self, per_client: int = 0, per_minute: int = 0, per_day: int = 0,
                 clock: Callable[[], float] = time.monotonic):
        self.per_client, self.per_minute, self.per_day = per_client, per_minute, per_day
        self._clock = clock
        self._lock = threading.Lock()
        self._clients: dict[str, deque[float]] = {}
        self._minute: deque[float] = deque()
        self._day: deque[float] = deque()

    @classmethod
    def from_env(cls, real_llm: bool = True) -> RateLimiter:
        """Limits from the environment. A variable that is not set falls back to its default for a
        real model, or to 0 (off) when no model is called."""
        def value(name: str) -> int:
            raw = os.environ.get(name, "").strip()
            if not raw:
                return DEFAULTS[name] if real_llm else 0
            try:
                return max(0, int(raw))
            except ValueError:
                raise ValueError(f"{name} must be a whole number (0 turns the limit off), not {raw!r}") from None
        return cls(per_client=value("FOMO_RATE_PER_CLIENT"), per_minute=value("FOMO_RATE_GLOBAL"),
                   per_day=value("FOMO_DAILY_CAP"))

    @property
    def enabled(self) -> bool:
        return bool(self.per_client or self.per_minute or self.per_day)

    def describe(self) -> str:
        return (f"per client {self.per_client or 'off'}/min, all clients {self.per_minute or 'off'}/min, "
                f"all clients {self.per_day or 'off'}/day")

    def check(self, client: str) -> Refusal | None:
        """Count one request from `client`, or say which limit refuses it (then nothing is counted)."""
        if not self.enabled:
            return None
        with self._lock:
            now = self._clock()
            mine = self._clients.get(client)
            if mine is None:
                mine = deque()
            windows = (("client", mine, self.per_client, MINUTE),
                       ("global", self._minute, self.per_minute, MINUTE),
                       ("daily", self._day, self.per_day, DAY))
            for name, hits, limit, window in windows:
                while hits and hits[0] <= now - window:
                    hits.popleft()
                if limit and len(hits) >= limit:
                    return Refusal(name, max(1, math.ceil(hits[0] + window - now)))
            for _, hits, limit, _ in windows:
                if limit:
                    hits.append(now)
            if self.per_client:
                self._clients[client] = mine
                if len(self._clients) > MAX_CLIENTS:
                    self._forget_idle(now)
            return None

    def _forget_idle(self, now: float) -> None:
        """Drop clients with no request in the last minute; if all are active, the oldest ones."""
        idle = [c for c, hits in self._clients.items() if not hits or hits[-1] <= now - MINUTE]
        for c in idle or list(self._clients)[: MAX_CLIENTS // 10]:
            del self._clients[c]


def forwarded_hops() -> int:
    raw = os.environ.get("FOMO_FORWARDED_HOPS", "").strip()
    try:
        return max(0, int(raw)) if raw else 0
    except ValueError:
        raise ValueError(f"FOMO_FORWARDED_HOPS must be a whole number, not {raw!r}") from None


def client_key(request: Request, hops: int = 0) -> str:
    """The caller's address: the socket peer, or with `hops` trusted proxies the entry that many
    places from the right of X-Forwarded-For (the peer again if the header is shorter than that)."""
    peer = request.client.host if request.client else "unknown"
    if hops <= 0:
        return peer
    entries = [e.strip() for e in request.headers.get("x-forwarded-for", "").split(",") if e.strip()]
    return entries[-hops] if len(entries) >= hops else peer
