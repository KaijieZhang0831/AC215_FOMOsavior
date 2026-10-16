"""Retrieval (RAG) interface the agent depends on.

Anything with a `retrieve(query, k) -> list[Chunk]` method works. Pick one with
FOMO_RETRIEVER:

  none (default)  no retrieved context
  fake            keyword match over sample chunks (data/fake_chunks.json, or FOMO_FAKE_CHUNKS)
  http            a RAG service at FOMO_RETRIEVER_URL:
                    POST {url}/retrieve  {"query": "...", "k": 5}  ->  {"chunks": [Chunk, ...]}
"""
from __future__ import annotations

import json
import os
import re
import urllib.request
from importlib import resources
from pathlib import Path
from typing import Protocol

from .contracts import Chunk

_WORD = re.compile(r"[a-z0-9]+")
_STOP = {"a", "an", "and", "are", "did", "do", "does", "for", "how", "in", "is", "it", "its",
         "many", "most", "of", "on", "or", "past", "than", "the", "to", "what", "which", "who"}


class Retriever(Protocol):
    name: str

    def retrieve(self, query: str, k: int = 5) -> list[Chunk]: ...


class FakeRetriever:
    """Stand-in until the real RAG pipeline exists: ranks sample chunks by word overlap."""
    name = "fake"

    def __init__(self, path: Path | str | None = None):
        text = (Path(path).read_text() if path
                else resources.files("agent").joinpath("data/fake_chunks.json").read_text())
        self.chunks = [Chunk.model_validate(c) for c in json.loads(text)]

    def retrieve(self, query: str, k: int = 5) -> list[Chunk]:
        q = set(_WORD.findall(query.lower())) - _STOP
        scored = []
        for c in self.chunks:
            words = set(_WORD.findall(f"{c.title or ''} {c.repo or ''} {c.text}".lower()))
            overlap = len(q & words)
            if overlap:
                scored.append(c.model_copy(update={"score": overlap / len(q)}))
        scored.sort(key=lambda c: c.score, reverse=True)
        return scored[:k]


class HttpRetriever:
    """Client for a RAG service that implements the contract in the module docstring."""
    name = "http"

    def __init__(self, url: str, timeout: float = 10):
        self.url, self.timeout = url.rstrip("/"), timeout

    def retrieve(self, query: str, k: int = 5) -> list[Chunk]:
        req = urllib.request.Request(
            f"{self.url}/retrieve", data=json.dumps({"query": query, "k": k}).encode(),
            headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            return [Chunk.model_validate(c) for c in json.load(r)["chunks"]]


def get_retriever(kind: str | None = None) -> Retriever | None:
    kind = kind or os.environ.get("FOMO_RETRIEVER") or "none"
    if kind == "none":
        return None
    if kind == "fake":
        return FakeRetriever(os.environ.get("FOMO_FAKE_CHUNKS") or None)
    if kind == "http":
        url = os.environ.get("FOMO_RETRIEVER_URL")
        if not url:
            raise ValueError("FOMO_RETRIEVER=http needs FOMO_RETRIEVER_URL")
        return HttpRetriever(url)
    raise ValueError(f"unknown FOMO_RETRIEVER {kind!r} (none | fake | http)")
