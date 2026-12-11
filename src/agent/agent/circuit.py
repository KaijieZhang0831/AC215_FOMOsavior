"""Circuit breaker for benchmark runs (evaluate.py): stop calling the model once the provider denies access.

A run sends hundreds of model calls in a row, and the runner never sees a failed one as an exception:
workflow.py turns it into behavior "error" (or, at the answer step, into a written-out result with no error),
and rubric.judge returns {"error": ...}. So the breaker wraps the model functions instead. It sees each
exception first, records what kind it is, and raises it again unchanged, so the workflow and the judge behave
exactly as before.

  policy_restriction  403 whose message cites the provider's terms of use      opens the breaker
  permission_denied   any other 403 (IAM, API or billing disabled, ...)        opens the breaker
  quota               429, after llm.py's own retries
  unavailable         5xx, after llm.py's own retries
  timeout             the call timed out
  other               anything else (bad request, missing settings, ...)

A 403 is never retried (llm.RETRY_CODES) and every later call would get the same reply, so the first one
opens the breaker; the two kinds stay apart in the report, and a 403 that does not cite the terms of use is
not reported as a policy restriction. The other kinds are counted and the run goes on, as before. A reply
that is not valid JSON is not a failed call: the model answered.

Once open, a guarded function raises CircuitOpen without calling the model. max_calls, if given, opens the
breaker the same way (reason "call_budget") when that many calls have been sent. A call here is one call of
the model function; llm.complete may try it up to 1 + llm.RETRIES times on a 429 or 5xx.

min_interval_s, if given, paces the run: a call waits until that many seconds have passed since the previous
call was sent. The defaults of both limits for a benchmark run are in budget.py.
"""
from __future__ import annotations

import re
import time
from collections import Counter
from typing import Callable

ACCESS_KINDS = ("policy_restriction", "permission_denied")   # the provider refuses this project's calls
MAX_ERROR_CHARS = 300                                          # of an error text kept in the report
_POLICY = re.compile(r"terms\s+of\s+(?:use|service)", re.IGNORECASE)
_TASK = re.compile(r"TASK: (\w+)")                             # first line of the agent's and the judge's prompts


class CircuitOpen(RuntimeError):
    """Raised by a guarded function instead of calling the model, once the breaker is open."""


def classify(exc: BaseException) -> str:
    """The kind of a failed model call (module docstring). Works on google.genai.errors.APIError (.code,
    .status, .message) and openai.APIStatusError (.status_code, .message) without importing either SDK, and on
    any other exception."""
    code = getattr(exc, "code", None)
    if not isinstance(code, int):   # openai's .code is a string such as "insufficient_quota"; the HTTP status is
        code = getattr(exc, "status_code", None)   # in .status_code
    code = code if isinstance(code, int) else None
    if code == 403:
        text = f"{getattr(exc, 'message', None) or ''} {exc}"
        return "policy_restriction" if _POLICY.search(text) else "permission_denied"
    if code == 429:
        return "quota"
    if isinstance(exc, TimeoutError) or "timeout" in type(exc).__name__.lower():   # httpx.ReadTimeout, ...
        return "timeout"
    if code is not None and code >= 500:
        return "unavailable"
    return "other"


def _step(prompt, role: str) -> str:
    """Which call this was: the prompt's TASK line (plan, answer, judge; an SQL retry reuses the plan prompt),
    else the role the function was guarded under."""
    m = _TASK.match(prompt) if isinstance(prompt, str) else None
    return m.group(1) if m else role


def _short(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {exc}"[:MAX_ERROR_CHARS]


class CircuitBreaker:
    def __init__(self, max_calls: int | None = None, min_interval_s: float = 0.0,
                 clock: Callable[[], float] | None = None, sleep: Callable[[float], None] | None = None):
        self.max_calls = max_calls
        self.min_interval_s = min_interval_s
        self.waited_s = 0.0                 # time spent waiting between calls
        self._clock, self._sleep = clock or time.monotonic, sleep or time.sleep
        self._last_sent: float | None = None
        self.sent = 0                       # calls that reached a model function
        self.succeeded = 0                  # of those, the ones that returned
        self.blocked = 0                    # calls refused because the breaker was open
        self.failed: Counter = Counter()    # failed calls by kind
        self.stopped: dict | None = None    # why the breaker opened: {"reason", "step", "error"}
        self._recent: list[dict] = []       # failed calls since the last drain()

    def guard(self, fn: Callable[[str], str], role: str) -> Callable[[str], str]:
        """`fn` behind the breaker. `role` names the call in the report when its prompt has no TASK line."""
        def guarded(prompt: str) -> str:
            step = _step(prompt, role)
            if self.stopped is None and self.max_calls is not None and self.sent >= self.max_calls:
                self.stopped = {"reason": "call_budget", "step": step,
                                "error": f"the budget of {self.max_calls} model calls is used up"}
            if self.stopped is not None:
                self.blocked += 1
                raise CircuitOpen(f"no model call sent, the run has stopped ({self.stopped['reason']})")
            self._pace()
            self.sent += 1
            try:
                out = fn(prompt)
            except Exception as e:
                kind = classify(e)
                self.failed[kind] += 1
                self._recent.append({"step": step, "kind": kind, "error": _short(e)})
                if kind in ACCESS_KINDS:
                    self.stopped = {"reason": kind, "step": step, "error": _short(e)}
                raise
            self.succeeded += 1
            return out
        return guarded

    def _pace(self) -> None:
        """Wait until min_interval_s has passed since the previous call was sent."""
        if self.min_interval_s > 0 and self._last_sent is not None:
            wait = self._last_sent + self.min_interval_s - self._clock()
            if wait > 0:
                self._sleep(wait)
                self.waited_s += wait
        self._last_sent = self._clock()

    def drain(self) -> list[dict]:
        """The failed calls since the last drain(): the ones made for the question just run."""
        recent, self._recent = self._recent, []
        return recent

    def calls(self) -> dict:
        return {"sent": self.sent, "succeeded": self.succeeded, "failed": dict(self.failed), "blocked": self.blocked}
