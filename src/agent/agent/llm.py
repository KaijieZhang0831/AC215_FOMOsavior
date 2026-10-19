"""LLM clients. Pick a provider with FOMO_LLM:

  vertex (default)  Gemini on Vertex AI: GCP_PROJECT (+ GCP_LOCATION) and Google credentials,
                    normally your gcloud ADC (README, "Vertex AI authentication (ADC)")
  gemini            Gemini API with GEMINI_API_KEY; no GCP project needed, handy for testing
  fake              offline stand-in for development, tests and the frontend (fake_llm.py)

LLM_MODEL picks the model (default gemini-3.8-flash).
"""
from __future__ import annotations

import os
from functools import partial
from typing import Callable

PROVIDERS = ("vertex", "gemini", "fake")
DEFAULT_MODEL = "gemini-3.8-flash"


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

    if provider == "gemini":
        return genai.Client(api_key=_env("GEMINI_API_KEY", "needed for FOMO_LLM=gemini"))
    return genai.Client(
        vertexai=True,
        project=_env("GCP_PROJECT", "set it in .env, or use FOMO_LLM=gemini or FOMO_LLM=fake"),
        # gemini-3.8-flash is offered on the global endpoint (and the us / eu multi-regions)
        location=os.environ.get("GCP_LOCATION") or "global",
    )


def complete(prompt: str, provider: str | None = None, json_mode: bool = True) -> str:
    provider = provider or provider_name()
    if provider == "fake":
        from .fake_llm import complete as fake
        return fake(prompt)
    if provider not in PROVIDERS:
        raise ValueError(f"unknown FOMO_LLM {provider!r} ({' | '.join(PROVIDERS)})")
    # keep a reference: the SDK closes its HTTP connection when the Client is garbage-collected,
    # so `_client(provider).models.generate_content(...)` fails with "client has been closed"
    client = _client(provider)
    # Gemini 3.x ignores temperature/top_p/top_k, so none are set; thinking_level stays at the model default.
    resp = client.models.generate_content(
        model=model_name(provider),
        contents=prompt,
        config={"response_mime_type": "application/json"} if json_mode else {},
    )
    return resp.text


def get_llm(provider: str | None = None) -> Callable[[str], str]:
    provider = provider or provider_name()
    if provider not in PROVIDERS:
        raise ValueError(f"unknown FOMO_LLM {provider!r} ({' | '.join(PROVIDERS)})")
    return partial(complete, provider=provider)
