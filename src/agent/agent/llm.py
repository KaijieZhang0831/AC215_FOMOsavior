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
"""
from __future__ import annotations

import os
import time
from functools import partial
from typing import Callable

PROVIDERS = ("vertex", "gemini", "openai", "fake")
DEFAULT_MODEL = "gemini-3.8-flash"
TIMEOUT_S = 45                           # per call: a stuck call fails instead of holding the request
RETRIES = 2                              # extra tries after a fast-failing error (RETRY_CODES), not after a
RETRY_CODES = {429, 500, 502, 503, 504}  # timeout; the SDK's own retry_options would retry timeouts too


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


def _client(provider: str, location: str | None = None):
    from google import genai  # imported lazily so tests don't need credentials

    http = {"timeout": TIMEOUT_S * 1000}  # milliseconds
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
        from .fake_llm import complete as fake
        return fake(prompt)
    if provider not in PROVIDERS:
        raise ValueError(f"unknown FOMO_LLM {provider!r} ({' | '.join(PROVIDERS)})")
    if provider == "openai":
        return _complete_openai(prompt, json_mode=json_mode, model=model or model_name(provider))
    from google.genai import errors

    # keep a reference: the SDK closes its HTTP connection when the Client is garbage-collected,
    # so `_client(provider).models.generate_content(...)` fails with "client has been closed"
    client = _client(provider, location)
    for attempt in range(RETRIES + 1):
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
            if e.code not in RETRY_CODES or attempt == RETRIES:
                raise
            time.sleep(2 ** attempt)  # 1 s, then 2 s


def _complete_openai(prompt: str, json_mode: bool, model: str) -> str:
    """FOMO_LLM=openai: one chat completion, with the same timeout and retry policy as the Gemini path."""
    import openai  # imported lazily, like the Gemini SDK

    # max_retries=0: retries happen here, on RETRY_CODES only, so a timeout is not retried (as above).
    # base_url=None makes the SDK use OPENAI_BASE_URL if set, else api.openai.com.
    client = openai.OpenAI(api_key=_env("OPENAI_API_KEY", "needed for FOMO_LLM=openai"),
                           base_url=os.environ.get("OPENAI_BASE_URL") or None,
                           timeout=TIMEOUT_S, max_retries=0)
    for attempt in range(RETRIES + 1):
        try:
            resp = client.chat.completions.create(
                model=model,
                messages=[{"role": "user", "content": prompt}],
                **({"response_format": {"type": "json_object"}} if json_mode else {}),
            )
            return resp.choices[0].message.content or ""
        except openai.APIStatusError as e:  # 429, 5xx: retry; 403 and other 4xx: raise at once
            if e.status_code not in RETRY_CODES or attempt == RETRIES:
                raise
            time.sleep(2 ** attempt)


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
