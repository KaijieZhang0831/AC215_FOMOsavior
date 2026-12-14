"""LLM clients. Pick a provider with FOMO_LLM:

  vertex (default)  Gemini on Vertex AI: GCP_PROJECT (+ GCP_LOCATION) and Google credentials,
                    normally your gcloud ADC (README, "Vertex AI authentication (ADC)")
  gemini            Gemini API with GEMINI_API_KEY; no GCP project needed, handy for testing
  openai            any OpenAI-compatible chat API (OpenAI, OpenRouter for Qwen / Kimi / ..., a local server):
                    OPENAI_API_KEY, OPENAI_BASE_URL (unset means api.openai.com) and LLM_MODEL, which has no
                    default here. An alternative for when Gemini is unavailable; vertex stays the default.
  fake              offline stand-in for development, tests and the frontend (fake_llm.py)

LLM_MODEL picks the model (default gemini-3.8-flash). LLM_ANSWER_MODEL, if set, is used for the workflow's
answer step only (e.g. a fine-tuned model's endpoint from src/training), with GCP_ANSWER_LOCATION for its region;
planning and SQL stay on LLM_MODEL. Both steps use the same provider.

Time: one try of a call may take TIMEOUT_S. The SDK sends that to Vertex as the server's deadline as well, so a
model that is still thinking then gets 504 DEADLINE_EXCEEDED. That is not tried again: the same prompt with the
same deadline would use it up again (it used to be tried twice more, so one call could take 138 s). Inside
time_budget() (workflow.run opens one per question, REQUEST_BUDGET_S) every try gets at most what is left of the
budget, and a call or retry with less than MIN_CALL_S left is not sent at all (BudgetExhausted). So no model call
of a question outlives its budget: the service stops calling the model, not just the page waiting for it.
"""
from __future__ import annotations

import os
import time
from contextlib import contextmanager
from contextvars import ContextVar
from functools import partial
from typing import Callable

PROVIDERS = ("vertex", "gemini", "openai", "fake")
DEFAULT_MODEL = "gemini-3.8-flash"
TIMEOUT_S = 45                      # per try: a stuck call fails instead of holding the request
RETRIES = 2                         # extra tries after a fast-failing error (RETRY_CODES); never after a timeout
RETRY_CODES = {429, 500, 502, 503}  # (the SDK's own retry_options would retry those) or a 504 DEADLINE_EXCEEDED
REQUEST_BUDGET_S = 75               # every model call of one question, retries included, ends within this
MIN_CALL_S = 5                      # a call or retry is not started with less than this left of the budget

_deadline: ContextVar[float | None] = ContextVar("fomo_llm_deadline", default=None)


def _clock() -> float:
    """Monotonic seconds for the time budget (tests replace it to simulate slow calls without waiting)."""
    return time.monotonic()


class BudgetExhausted(TimeoutError):
    """Too little of the question's time budget is left for another model call; none was sent."""


@contextmanager
def time_budget(seconds: float | None):
    """Model calls made inside share one deadline, `seconds` from now. None: no deadline (TIMEOUT_S per try)."""
    token = _deadline.set(None if seconds is None else _clock() + seconds)
    try:
        yield
    finally:
        _deadline.reset(token)


def time_left() -> float | None:
    """Seconds left of the current time budget, None outside one."""
    end = _deadline.get()
    return None if end is None else end - _clock()


def attempt_timeout() -> float:
    """Seconds the next try may take: TIMEOUT_S, or what is left of the budget if that is less.
    Raises BudgetExhausted when less than MIN_CALL_S is left."""
    left = time_left()
    if left is None:
        return TIMEOUT_S
    if left < MIN_CALL_S:
        raise BudgetExhausted(f"{max(left, 0.0):.1f} s left of the time budget for this question, so no model "
                              f"call was sent")
    return min(TIMEOUT_S, left)


def retry_wait(code, attempt: int) -> float | None:
    """Seconds to wait before trying a failed call again, or None to give up: the error is not one of
    RETRY_CODES (a 504 DEADLINE_EXCEEDED, a 403, a 400, ...), the tries are used up, or the wait and another
    try would not fit in the time budget."""
    if code not in RETRY_CODES or attempt >= RETRIES:
        return None
    wait = 2 ** attempt   # 1 s, then 2 s
    left = time_left()
    if left is not None and left - wait < MIN_CALL_S:
        return None
    return wait


def provider_name() -> str:
    return os.environ.get("FOMO_LLM") or "vertex"


def model_name(provider: str | None = None) -> str:
    provider = provider or provider_name()
    if provider == "fake":
        return "fake"
    if provider == "openai":   # the Gemini default means nothing to another provider
        return _env("LLM_MODEL", "FOMO_LLM=openai needs a model name, e.g. qwen/qwen3-235b-a22b on OpenRouter")
    return os.environ.get("LLM_MODEL") or DEFAULT_MODEL


def _env(name: str, hint: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(f"{name} is not set ({hint})")
    return value


def answer_model_name(provider: str | None = None) -> str:
    """The model for the answer step: LLM_ANSWER_MODEL, else the same model as every other step."""
    if (provider or provider_name()) == "fake":
        return "fake"
    return os.environ.get("LLM_ANSWER_MODEL") or model_name(provider)


def models_label(provider: str | None = None) -> str:
    """The model(s) a workflow run uses, for traces and logs: "m", or "m + answer a" when they differ."""
    plan, ans = model_name(provider), answer_model_name(provider)
    return plan if plan == ans else f"{plan} + answer {ans}"


def _client(provider: str, location: str | None = None, timeout_s: float = TIMEOUT_S):
    from google import genai  # imported lazily so tests don't need credentials

    # milliseconds; the SDK also sends it as X-Server-Timeout, Vertex's deadline for the call
    http = {"timeout": int(timeout_s * 1000)}
    if provider == "gemini":
        return genai.Client(api_key=_env("GEMINI_API_KEY", "needed for FOMO_LLM=gemini"), http_options=http)
    return genai.Client(
        vertexai=True,
        project=_env("GCP_PROJECT", "set it in .env, or use FOMO_LLM=gemini or FOMO_LLM=fake"),
        # gemini-3.8-flash is offered on the global endpoint (and the us / eu multi-regions)
        location=location or os.environ.get("GCP_LOCATION") or "global",
        http_options=http,
    )


def complete(prompt: str, provider: str | None = None, json_mode: bool = True,
             model: str | None = None, location: str | None = None, minimal_thinking: bool = False) -> str:
    provider = provider or provider_name()
    if provider == "fake":
        attempt_timeout()   # the offline stand-in keeps to the time budget too
        from .fake_llm import complete as fake
        return fake(prompt)
    if provider not in PROVIDERS:
        raise ValueError(f"unknown FOMO_LLM {provider!r} ({' | '.join(PROVIDERS)})")
    if provider == "openai":
        return _complete_openai(prompt, json_mode=json_mode, model=model or model_name(provider))
    from google.genai import errors

    for attempt in range(RETRIES + 1):
        # a client per try, with the try's own timeout (what is left of the budget). Keep the reference: the SDK
        # closes its HTTP connection when the Client is garbage-collected, so
        # `_client(provider).models.generate_content(...)` fails with "client has been closed"
        client = _client(provider, location, attempt_timeout())
        try:
            # Gemini 3.x ignores temperature/top_p/top_k, so none are set; thinking_level stays at the model default.
            resp = client.models.generate_content(
                model=model or model_name(provider),
                contents=prompt,
                config={**({"response_mime_type": "application/json"} if json_mode else {}),
                        # Vertex recommends MINIMAL thinking for tuned Gemini 3 models: tuning teaches the
                        # answer directly, without the thinking steps
                        **({"thinking_config": {"thinking_level": "MINIMAL"}} if minimal_thinking else {})},
            )
            return resp.text
        except errors.APIError as e:  # 429 quota, 503 overloaded, ...: these fail fast, so retry them
            wait = retry_wait(e.code, attempt)
            if wait is None:
                raise
            time.sleep(wait)


def _complete_openai(prompt: str, json_mode: bool, model: str) -> str:
    """FOMO_LLM=openai: one chat completion, with the same timeout, budget and retry policy as the Gemini path."""
    import openai  # imported lazily, like the Gemini SDK

    key = _env("OPENAI_API_KEY", "needed for FOMO_LLM=openai")
    for attempt in range(RETRIES + 1):
        # max_retries=0: retries happen here, on RETRY_CODES only, so a timeout is not retried (as above).
        # base_url=None makes the SDK use OPENAI_BASE_URL if set, else api.openai.com.
        client = openai.OpenAI(api_key=key, base_url=os.environ.get("OPENAI_BASE_URL") or None,
                               timeout=attempt_timeout(), max_retries=0)
        try:
            resp = client.chat.completions.create(
                model=model,
                messages=[{"role": "user", "content": prompt}],
                **({"response_format": {"type": "json_object"}} if json_mode else {}),
            )
            return resp.choices[0].message.content or ""
        except openai.APIStatusError as e:  # 429, 500-503: retry; 504, 403 and other 4xx: raise at once
            wait = retry_wait(e.status_code, attempt)
            if wait is None:
                raise
            time.sleep(wait)


def get_llm(provider: str | None = None) -> Callable[[str], str]:
    provider = provider or provider_name()
    if provider not in PROVIDERS:
        raise ValueError(f"unknown FOMO_LLM {provider!r} ({' | '.join(PROVIDERS)})")
    return partial(complete, provider=provider)


def get_answer_llm(provider: str | None = None) -> Callable[[str], str] | None:
    """The answer step's LLM when LLM_ANSWER_MODEL is set; None means use the same LLM as the other steps."""
    provider = provider or provider_name()
    model = os.environ.get("LLM_ANSWER_MODEL")
    if provider == "fake" or not model:
        return None
    return partial(complete, provider=provider, model=model, location=os.environ.get("GCP_ANSWER_LOCATION") or None,
                   minimal_thinking="/endpoints/" in model)
