"""LLM clients. Pick a provider with FOMO_LLM:

  vertex (default)  Gemini on Vertex AI: GCP_PROJECT (+ GCP_LOCATION) and Google credentials,
                    normally your gcloud ADC (README, "Vertex AI authentication (ADC)")
  gemini            Gemini API with GEMINI_API_KEY; no GCP project needed, handy for testing
  fake              offline stand-in for development, tests and the frontend (fake_llm.py)

LLM_MODEL picks the model (default gemini-3.8-flash).
"""
from __future__ import annotations

import os
import time
from functools import partial
from typing import Callable

PROVIDERS = ("vertex", "gemini", "fake")
DEFAULT_MODEL = "gemini-3.8-flash"
TIMEOUT_S = 45                           # per call: a stuck call fails instead of holding the request
RETRIES = 2                              # extra tries after a fast-failing error (RETRY_CODES), not after a
RETRY_CODES = {429, 500, 502, 503, 504}  # timeout; the SDK's own retry_options would retry timeouts too


def provider_name() -> str:
    return os.environ.get("FOMO_LLM") or "vertex"


def model_name(provider: str | None = None) -> str:
    if (provider or provider_name()) == "fake":
        return "fake"
    return os.environ.get("LLM_MODEL") or DEFAULT_MODEL


def _env(name: str, hint: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(f"{name} is not set ({hint})")
    return value


def _client(provider: str):
    from google import genai  # imported lazily so tests don't need credentials

    http = {"timeout": TIMEOUT_S * 1000}  # milliseconds
    if provider == "gemini":
        return genai.Client(api_key=_env("GEMINI_API_KEY", "needed for FOMO_LLM=gemini"), http_options=http)
    return genai.Client(
        vertexai=True,
        project=_env("GCP_PROJECT", "set it in .env, or use FOMO_LLM=gemini or FOMO_LLM=fake"),
        # gemini-3.8-flash is offered on the global endpoint (and the us / eu multi-regions)
        location=os.environ.get("GCP_LOCATION") or "global",
        http_options=http,
    )


def complete(prompt: str, provider: str | None = None, json_mode: bool = True) -> str:
    provider = provider or provider_name()
    if provider == "fake":
        from .fake_llm import complete as fake
        return fake(prompt)
    if provider not in PROVIDERS:
        raise ValueError(f"unknown FOMO_LLM {provider!r} ({' | '.join(PROVIDERS)})")
    from google.genai import errors

    # keep a reference: the SDK closes its HTTP connection when the Client is garbage-collected,
    # so `_client(provider).models.generate_content(...)` fails with "client has been closed"
    client = _client(provider)
    for attempt in range(RETRIES + 1):
        try:
            # Gemini 3.x ignores temperature/top_p/top_k, so none are set; thinking_level stays at the model default.
            resp = client.models.generate_content(
                model=model_name(provider),
                contents=prompt,
                config={"response_mime_type": "application/json"} if json_mode else {},
            )
            return resp.text
        except errors.APIError as e:  # 429 quota, 503 overloaded, ...: these fail fast, so retry them
            if e.code not in RETRY_CODES or attempt == RETRIES:
                raise
            time.sleep(2 ** attempt)  # 1 s, then 2 s


def get_llm(provider: str | None = None) -> Callable[[str], str]:
    provider = provider or provider_name()
    if provider not in PROVIDERS:
        raise ValueError(f"unknown FOMO_LLM {provider!r} ({' | '.join(PROVIDERS)})")
    return partial(complete, provider=provider)
