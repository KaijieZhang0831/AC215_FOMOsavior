"""LLM client (Vertex AI Gemini). Swap this module to change providers."""
from __future__ import annotations

import os


def complete(prompt: str) -> str:
    from google import genai  # imported lazily so tests don't need credentials

    client = genai.Client(
        vertexai=True,
        project=os.environ["GCP_PROJECT"],
        location=os.environ.get("GCP_LOCATION", "us-central1"),
    )
    resp = client.models.generate_content(
        model=os.environ.get("LLM_MODEL", "gemini-2.5-flash"),
        contents=prompt,
        config={"temperature": 0, "response_mime_type": "application/json"},
    )
    return resp.text
