"""Retrieval (RAG) interface the agent depends on.

Anything with a `retrieve(query, k) -> list[Chunk]` method works. Pick one with
FOMO_RETRIEVER:

  none (default)  no retrieved context
  fake            keyword match over sample chunks (data/fake_chunks.json, or FOMO_FAKE_CHUNKS)
  corpus          keyword match over the documents the corpus daemon (src/corpus) publishes in
                  FOMO_CORPUS_DIR (default data/): docs.jsonl (READMEs, release notes, HN
                  threads). Hot lists are not retrieved: hot.json ranks only search hits (seed
                  projects get no rank) and a retrieved list covers one area's top, so "what is
                  hot" questions go to SQL over repo_trends instead
  rag             the vector store in src/rag, in process (rag.retrieve.retrieve). Needs that
                  package: `uv run --project src/agent --with-editable src/rag ...`
  http            a RAG service at FOMO_RETRIEVER_URL:
                    POST {url}/retrieve  {"query": "...", "k": 5}  ->  {"chunks": [Chunk, ...]}
  hybrid          corpus and http together (HybridRetriever): both run for every question and their
                  rankings are merged, so exact names and versions (keyword) and paraphrases (vector)
                  both find their document. If the RAG service fails, the keyword results are used alone.
                  FOMO_HYBRID_WEIGHTS=<keyword>:<vector> (default 1:10) weights the two rankings

to_chunk() also reads the formats src/rag and src/corpus produce today, so they plug in
as they are.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import logging
import re
import threading
import urllib.request
from importlib import resources
from pathlib import Path
from typing import Protocol

from .contracts import Chunk

log = logging.getLogger("agent.retrieval")

MAX_CHARS = 1500     # longest chunk text sent to the LLM (READMEs can be 50k characters)


class Retriever(Protocol):
    name: str

    def retrieve(self, query: str, k: int = 5) -> list[Chunk]: ...


# ---------- formats -> Chunk ----------

def _clip(text: str, n: int = MAX_CHARS) -> str:
    return text if len(text) <= n else text[:n].rsplit(" ", 1)[0] + " …"


def _doc_fields(d: dict) -> dict:
    """Chunk fields from a src/corpus document's fields (src/rag stores missing ones as "")."""
    meta = {k: d[k] for k in ("domain", "doc_type", "event_time", "lang") if d.get(k) not in (None, "")}
    meta["origin"] = d.get("source")
    return {"source": d.get("doc_type") or "doc", "title": d.get("title") or None,
            "url": d.get("source_url") or None, "repo": d.get("repo_name") or None, "metadata": meta}


def to_chunk(d: dict) -> Chunk:
    """Map the retrieval formats in this repo onto Chunk:

      - Chunk itself (fake_chunks.json, HTTP services that follow the contract)
      - src/corpus docs.jsonl records: doc_id, doc_type, source (github|hn), source_url,
        repo_name, domain, title, text, event_time, ...
      - src/rag retrieve() results: text, source, section, distance (cosine distance, lower
        = closer); they carry no id, so one is derived from the content. src/rag's index also
        stores each chunk's document fields (doc_id, title, source_url, repo_name, ...): if
        retrieve() passes them on, they become the chunk's title, link and repo
    """
    if "section" in d or "distance" in d:  # before doc_id: rag results can carry the document's fields
        file, section = d.get("source") or "rag", d.get("section") or ""
        dist = d.get("distance")
        score = d["score"] if d.get("score") is not None else (None if dist is None else round(1 - float(dist), 4))
        fields = (_doc_fields(d) if d.get("doc_id")
                  else {"source": "knowledge", "title": None, "url": None, "repo": None, "metadata": {"file": file}})
        name = fields["title"] or fields["repo"] or file
        fields["title"] = f"{name} > {section}" if section else name
        fields["metadata"].update(section=section, distance=dist)
        # one document has many chunks, so the id comes from the content even when doc_id is known
        digest = hashlib.sha1(f"{file}|{section}|{d['text']}".encode()).hexdigest()[:12]
        cid = d.get("id") or d.get("chunk_id") or f"{d.get('doc_id') or 'rag'}:{digest}"
        return Chunk(id=cid, text=_clip(d["text"]), score=score, **fields)
    if "doc_id" in d:
        return Chunk(id=d["doc_id"], text=_clip(d.get("text") or ""), **_doc_fields(d))
    return Chunk.model_validate(d)


# ---------- keyword retrieval (stand-in for vector search) ----------

_WORD = re.compile(r"[a-z0-9]+")


def _stem(w: str) -> str:
    return w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w


_STOP = {_stem(w) for w in (
    "a an and any are can did do does for from good have how i in is it its just many me most "
    "my of on or our past project right than that the there these this to us we what which who "
    "will with you").split()}


def _tokens(text: str) -> set[str]:
    return {_stem(w) for w in _WORD.findall(text.lower())} - _STOP


class KeywordRetriever:
    """Ranks chunks by the share of query words they contain."""

    def __init__(self, chunks: list[Chunk], name: str = "keyword"):
        self.name, self.chunks = name, chunks
        self._words = [_tokens(f"{c.title or ''} {c.repo or ''} {c.text}") for c in chunks]

    def retrieve(self, query: str, k: int = 5) -> list[Chunk]:
        q = _tokens(query)
        if not q:
            return []
        scored = []
        for c, words in zip(self.chunks, self._words):
            overlap = len(q & words)
            if overlap:
                scored.append(c.model_copy(update={"score": round(overlap / len(q), 3)}))
        scored.sort(key=lambda c: c.score, reverse=True)
        return scored[:k]


class FakeRetriever(KeywordRetriever):
    """Sample chunks until the real pipeline is available."""

    def __init__(self, path: Path | str | None = None):
        text = (Path(path).read_text() if path
                else resources.files("agent").joinpath("data/fake_chunks.json").read_text())
        super().__init__([to_chunk(c) for c in json.loads(text)], name="fake")


class CorpusRetriever(KeywordRetriever):
    """Keyword search over the documents the corpus daemon publishes (src/corpus/corpus/publish.py).

    Reads the published docs.jsonl, never the corpus database, as the corpus README asks. The
    bucket copy is docs.jsonl.gz (agent/fetch_data.py); it is read compressed, because a Cloud Run
    container's files live in memory.
    """

    def __init__(self, corpus_dir: Path | str = "data"):
        plain, packed = Path(corpus_dir) / "docs.jsonl", Path(corpus_dir) / "docs.jsonl.gz"
        if plain.exists():
            f = open(plain, encoding="utf-8")
        elif packed.exists():
            f = gzip.open(packed, "rt", encoding="utf-8")
        else:
            raise FileNotFoundError(f"no docs.jsonl in {corpus_dir}: run the corpus daemon first")
        with f:
            super().__init__([to_chunk(json.loads(line)) for line in f if line.strip()], name="corpus")


# ---------- other retrievers ----------

class RagRetriever:
    """The vector store in src/rag, called in process: rag.retrieve.retrieve(query, top_k)."""
    name = "rag"

    def __init__(self):
        try:
            from rag.retrieve import retrieve
        except ImportError as e:
            raise RuntimeError("FOMO_RETRIEVER=rag needs the src/rag package, e.g. "
                               "`uv run --project src/agent --with-editable src/rag ...`") from e
        self._retrieve = retrieve

    def retrieve(self, query: str, k: int = 5) -> list[Chunk]:
        return [to_chunk(r) for r in self._retrieve(query, top_k=k)]


class HttpRetriever:
    """Client for a RAG service. Accepts {"chunks": [...]}, {"results": [...]} or a bare list."""
    name = "http"

    def __init__(self, url: str, timeout: float = 10):
        self.url, self.timeout = url.rstrip("/"), timeout

    def retrieve(self, query: str, k: int = 5) -> list[Chunk]:
        req = urllib.request.Request(
            f"{self.url}/retrieve", data=json.dumps({"query": query, "k": k}).encode(),
            headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            body = json.load(r)
        items = body if isinstance(body, list) else (body.get("chunks") or body.get("results") or [])
        return [to_chunk(c) for c in items]


# ---------- keyword + vector ----------

def document_id(chunk: Chunk) -> str:
    """The document a chunk belongs to. A corpus hit is a whole document (id = doc_id); a vector hit is one
    chunk of it, with the id to_chunk() builds: "<doc_id>:<digest of the chunk>"."""
    if "section" in chunk.metadata or "distance" in chunk.metadata:
        return chunk.id.rsplit(":", 1)[0]
    return chunk.id


HYBRID_WEIGHTS = (1.0, 10.0)   # keyword, vector: see HybridRetriever


class HybridRetriever:
    """Keyword and vector retrieval together, merged with reciprocal rank fusion (RRF).

    Both retrievers answer every query with their own ranking. The two rankings cannot be merged by score
    (share of query words vs. cosine similarity), so each document gets 1 / (rrf_k + rank) from every list
    it is in and the sums are compared: a document both retrievers rank high comes first. rrf_k = 60 is the
    constant from the original RRF paper (Cormack et al., 2009).

    The lists differ in grain: the keyword retriever returns whole documents, the vector retriever returns
    chunks, several of which can come from one document. Ranks are therefore counted per document (a
    document's vector rank is that of its best chunk). What is handed to the agent is the document's most
    relevant chunk when the vector retriever found one (`per_document` chunks, 1 by default, so one long
    README cannot fill the context), otherwise the keyword hit (the start of the document).

    `weights` (keyword, vector) scale each list's contribution. The defaults were chosen on the 131 benchmark
    questions that name their evidence documents (`agent retrieval-eval`, 2026-11-21, index of 139,307 chunks),
    Hit@5 / MRR:

        keyword alone                          0.176 / 0.139
        vector alone                           0.649 / 0.541
        hybrid 1:1,  2 chunks per document     0.580 / 0.389    the weaker list pushes good vector hits out
        hybrid 1:10, 2 chunks per document     0.634 / 0.540
        hybrid 1:10, 1 chunk per document      0.672 / 0.549    the default: five results are five documents

    With a vector weight of 3 or more every vector hit ranks above a keyword-only hit, which leaves the
    keyword list two jobs: lifting documents both lists agree on, and filling the result when the vector
    list is short or its service is down. One chunk per document matters more than the weight: with two,
    five results cover about three documents.

    A failing retriever does not fail the question: the other one's results are returned and the error is
    kept in `last_error` (workflow.run copies it into trace.retrieval_error). Only when both fail does
    retrieve() raise.
    """
    name = "hybrid"

    def __init__(self, keyword: Retriever, vector: Retriever, pool: int = 20, rrf_k: int = 60,
                 per_document: int = 1, weights: tuple[float, float] = HYBRID_WEIGHTS):
        if min(weights) < 0 or not any(weights):
            raise ValueError("weights must be two numbers >= 0, not both 0")
        self.keyword, self.vector, self.weights = keyword, vector, weights
        self.pool, self.rrf_k, self.per_document = pool, rrf_k, per_document
        self._state = threading.local()      # last_error is per request thread

    @property
    def last_error(self) -> str | None:
        return getattr(self._state, "error", None)

    def _ask(self, retriever: Retriever, query: str, errors: list[str]) -> list[Chunk]:
        try:
            return retriever.retrieve(query, self.pool)
        except Exception as e:
            errors.append(f"{retriever.name}: {type(e).__name__}: {e}")
            return []

    def retrieve(self, query: str, k: int = 5) -> list[Chunk]:
        errors: list[str] = []
        keyword = self._ask(self.keyword, query, errors)
        vector = self._ask(self.vector, query, errors)
        self._state.error = "; ".join(errors) or None
        if len(errors) == 2:
            raise RuntimeError(f"both retrievers failed ({self._state.error})")
        if errors:
            log.warning("hybrid retrieval degraded: %s", self._state.error)

        scores: dict[str, float] = {}
        found_by: dict[str, list[str]] = {}
        for label, hits, weight in (("keyword", keyword, self.weights[0]), ("vector", vector, self.weights[1])):
            rank = 0
            for chunk in hits:
                doc = document_id(chunk)
                if label in found_by.get(doc, []):
                    continue                  # a later chunk of a document already ranked in this list
                rank += 1
                scores[doc] = scores.get(doc, 0.0) + weight / (self.rrf_k + rank)
                found_by.setdefault(doc, []).append(label)
        order = sorted(scores, key=lambda doc: scores[doc], reverse=True)   # stable: ties keep keyword-first order

        chunks_of: dict[str, list[Chunk]] = {}
        for chunk in vector:
            chunks_of.setdefault(document_id(chunk), []).append(chunk)
        whole = {document_id(chunk): chunk for chunk in reversed(keyword)}

        merged: list[Chunk] = []
        for doc in order:
            picked = chunks_of.get(doc, [])[:self.per_document] or [whole[doc]]
            for chunk in picked:
                merged.append(chunk.model_copy(update={
                    "score": round(scores[doc], 5),
                    "metadata": {**chunk.metadata, "retrievers": found_by[doc]}}))
        return merged[:k]


def hybrid_weights(text: str | None) -> tuple[float, float]:
    """FOMO_HYBRID_WEIGHTS="<keyword>:<vector>", e.g. "1:3"; unset means the measured default, 1:10."""
    if not text:
        return HYBRID_WEIGHTS
    try:
        keyword, vector = (float(part) for part in text.split(":"))
    except ValueError:
        raise ValueError(f"FOMO_HYBRID_WEIGHTS must look like 1:3 (keyword:vector), got {text!r}") from None
    return (keyword, vector)


def get_retriever(kind: str | None = None) -> Retriever | None:
    kind = kind or os.environ.get("FOMO_RETRIEVER") or "none"
    if kind == "none":
        return None
    if kind == "fake":
        return FakeRetriever(os.environ.get("FOMO_FAKE_CHUNKS") or None)
    if kind == "corpus":
        return CorpusRetriever(os.environ.get("FOMO_CORPUS_DIR") or "data")
    if kind == "rag":
        return RagRetriever()
    if kind == "http":
        url = os.environ.get("FOMO_RETRIEVER_URL")
        if not url:
            raise ValueError("FOMO_RETRIEVER=http needs FOMO_RETRIEVER_URL")
        return HttpRetriever(url)
    if kind == "hybrid":
        url = os.environ.get("FOMO_RETRIEVER_URL")
        if not url:
            raise ValueError("FOMO_RETRIEVER=hybrid needs FOMO_RETRIEVER_URL (the RAG service)")
        return HybridRetriever(CorpusRetriever(os.environ.get("FOMO_CORPUS_DIR") or "data"), HttpRetriever(url),
                               weights=hybrid_weights(os.environ.get("FOMO_HYBRID_WEIGHTS")))
    raise ValueError(f"unknown FOMO_RETRIEVER {kind!r} (none | fake | corpus | rag | http | hybrid)")
