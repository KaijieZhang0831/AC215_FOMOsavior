"""Shared fixtures: a temporary Chroma store, a deterministic embedding and corpus-shaped documents.

The real index embeds with Chroma's default MiniLM model, which is downloaded on first use. The
tests replace it with HashEmbedding (words hashed into a fixed-size vector), so the suite needs
no model and no network, and a query still ranks the chunks that share its words first.
"""
from __future__ import annotations

import hashlib
import json
import math
import re

import pytest
from chromadb import Documents, EmbeddingFunction, Embeddings

_WORD = re.compile(r"[a-z0-9]+")


class HashEmbedding(EmbeddingFunction):
    """Bag-of-words embedding: each word adds 1 to the dimension its hash points at; L2-normalised."""

    def __init__(self, dim: int = 256):
        self.dim = dim

    def __call__(self, input: Documents) -> Embeddings:
        vectors = []
        for text in input:
            v = [0.0] * self.dim
            for word in _WORD.findall(text.lower()):
                v[int(hashlib.md5(word.encode()).hexdigest(), 16) % self.dim] += 1.0
            norm = math.sqrt(sum(x * x for x in v)) or 1.0
            vectors.append([x / norm for x in v])
        return vectors

    @staticmethod
    def name() -> str:
        return "fomo-test-hash"

    def get_config(self) -> dict:
        return {"dim": self.dim}

    @staticmethod
    def build_from_config(config: dict) -> "HashEmbedding":
        return HashEmbedding(config.get("dim", 256))


def corpus_doc(doc_id: str, doc_type: str, repo: str, title: str, text: str, *, source: str = "github",
               domain: str = "local-llm", url: str | None = None, valid_to: str | None = None,
               content_hash: str | None = None) -> dict:
    """One docs.jsonl line with the fields src/corpus publishes (corpus/publish.py)."""
    return {
        "doc_id": doc_id, "doc_type": doc_type, "source": source,
        "source_url": url or f"https://github.com/{repo}", "repo_id": int(hashlib.md5(repo.encode()).hexdigest(), 16) % 10_000,
        "repo_name": repo, "domain": domain, "title": title, "text": text, "lang": "en",
        "n_chars": len(text), "event_time": "2026-10-01T00:00:00", "valid_from": "2026-10-01T00:00:00",
        "valid_to": valid_to, "content_hash": content_hash or hashlib.sha256(text.encode()).hexdigest(),
        "fetch_id": 1, "meta": "{}",
    }


SAMPLE_DOCS = [
    corpus_doc("gh_readme:1", "readme", "duckdb/duckdb", "duckdb/duckdb README",
               "# duckdb/duckdb\n\nDuckDB is an analytical in-process SQL database.\n\n"
               "## Installation\n\nInstall the Python package with pip install duckdb.\n\n"
               "## Usage\n\nOpen a connection and run SQL queries over Parquet files.",
               domain="analytical-engines"),
    corpus_doc("gh_release:2", "release_note", "ollama/ollama", "ollama/ollama v0.40.5",
               "# v0.40.5\n\n## What's Changed\n\nNew cloud models: clef:cloud and clef-flash:cloud "
               "can now run in the cloud.\n\n## Fixes\n\nFixed a crash when loading large models on Windows."),
    corpus_doc("hn_story:3", "hn_story", "ollama/ollama", "Show HN: Ollama runs large models on your desktop",
               "# Show HN: Ollama runs large models on your desktop\n\nA thread about running language "
               "models locally with Ollama.", source="hn", url="https://news.ycombinator.com/item?id=3"),
    corpus_doc("gh_readme:4", "readme", "meilisearch/meilisearch", "meilisearch/meilisearch README",
               "# meilisearch/meilisearch\n\nMeilisearch is a fast search engine with typo tolerance.\n\n"
               "## Features\n\nHybrid search, filtering and faceting.", domain="search-engines"),
]

# an earlier version of the DuckDB README: valid_to is set, so it must never be indexed
SUPERSEDED_DOC = corpus_doc("gh_readme:1", "readme", "duckdb/duckdb", "duckdb/duckdb README",
                            "# duckdb/duckdb\n\nOutdated text about quack protocol internals.",
                            domain="analytical-engines", valid_to="2026-10-01T00:00:00")


@pytest.fixture
def store(tmp_path, monkeypatch):
    """Point rag.store at an empty Chroma directory and the offline embedding."""
    monkeypatch.setenv("FOMO_CHROMA_PATH", str(tmp_path / "vector_db"))
    monkeypatch.setattr("rag.store.get_embedding_function", lambda: HashEmbedding())
    return tmp_path


@pytest.fixture
def docs_file(tmp_path):
    """docs.jsonl with four current documents and one superseded version."""
    path = tmp_path / "docs.jsonl"
    lines = [json.dumps(d) for d in [SUPERSEDED_DOC, *SAMPLE_DOCS]]
    path.write_text("\n".join(lines) + "\n\n", encoding="utf-8")   # trailing blank line on purpose
    return path


@pytest.fixture
def indexed(store, docs_file):
    """The sample documents indexed into the temporary store; returns the number of chunks."""
    from rag.index import build_index

    return build_index(input_path=str(docs_file))
