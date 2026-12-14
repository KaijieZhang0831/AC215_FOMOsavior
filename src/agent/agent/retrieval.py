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
                  a question that names a tracked repository is also asked with the service's
                  repo_name filter, and a release of a version it names comes first (HttpRetriever)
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
from typing import Callable, Protocol

from .contracts import Chunk

log = logging.getLogger("agent.retrieval")

MAX_CHARS = 1500     # longest chunk text sent to the LLM (READMEs can be 50k characters)
OPENING_CHARS = 600  # of a README's start, put in front of a later chunk of it (HybridRetriever)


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
        if d.get("chunk_index") is not None:
            fields["metadata"]["chunk_index"] = d["chunk_index"]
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
        self._by_id: dict[str, Chunk] | None = None

    def document(self, doc_id: str) -> Chunk | None:
        """The chunk with this id: for the corpus, a whole document from its start (built on first use)."""
        if self._by_id is None:
            self._by_id = {c.id: c for c in self.chunks}
        return self._by_id.get(doc_id)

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
    """Client for a RAG service. Accepts {"chunks": [...]}, {"results": [...]} or a bare list.

    With `repos` (a function returning the tracked repositories' names), a question that names a tracked
    repository is asked twice: as it is, and restricted to those repositories (the service's repo_name
    filter). The two rankings are merged per document by reciprocal rank fusion, and a release whose
    version the question names ("Polars 2.0", "Gitea 28.x") comes first. On the 131 benchmark questions
    that name their evidence documents (`agent retrieval-eval`, 2026-12-01) this raised Hit@5 from 0.649 to
    0.756 and MRR from 0.541 to 0.610, and lost no question.

    A document is returned as one chunk, except two kinds that get up to `max_parts` chunks joined:
    - a release of the version the question names also brings its "Breaking changes" section and its
      start (chunk 0, where release notes put the highlights), when the filtered search found them;
    - for a question about licences, each named repository's README passage closest to "license" is
      searched (filtered to that repository's README) and added to that README.
    """
    name = "http"

    def __init__(self, url: str, timeout: float = 10, repos: Callable[[], list[str]] | None = None,
                 pool: int = 20, repo_pool: int = 50, rrf_k: int = 60, max_parts: int = 3):
        self.url, self.timeout, self.repos = url.rstrip("/"), timeout, repos
        self.pool, self.repo_pool, self.rrf_k = pool, repo_pool, rrf_k   # the service allows k <= 50
        self.max_parts = max_parts

    def _post(self, query: str, k: int, repo_name: list[str] | None = None,
              doc_type: str | None = None) -> list[Chunk]:
        payload: dict = {"query": query, "k": k}
        if repo_name:
            payload["repo_name"] = repo_name
        if doc_type:
            payload["doc_type"] = doc_type
        req = urllib.request.Request(
            f"{self.url}/retrieve", data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            body = json.load(r)
        items = body if isinstance(body, list) else (body.get("chunks") or body.get("results") or [])
        return [to_chunk(c) for c in items]

    def _named(self, query: str) -> list[str]:
        if self.repos is None:
            return []
        try:
            return named_repos(query, self.repos())
        except Exception as e:   # no repository list yet: plain retrieval
            log.warning("repository names unavailable: %s: %s", type(e).__name__, e)
            return []

    def retrieve(self, query: str, k: int = 5) -> list[Chunk]:
        names = self._named(query)
        if not names:
            return self._post(query, k)
        plain = self._post(query, max(k, self.pool))
        try:
            only = self._post(query, self.repo_pool, names)
        except Exception as e:   # an extra search, like the licence one: its failure keeps the plain ranking
            log.warning("repository-filtered search failed for %s: %s: %s", names, type(e).__name__, e)
            only = []
        versions = question_versions(query)
        scores: dict[str, float] = {}
        found: dict[str, list[Chunk]] = {}      # every chunk seen per document, best ranked first
        for hits in (plain, only):
            ranked: list[str] = []
            for chunk in hits:
                doc = document_id(chunk)
                if chunk.id not in {c.id for c in found.get(doc, [])}:
                    found.setdefault(doc, []).append(chunk)
                if doc in ranked:
                    continue
                ranked.append(doc)
                scores[doc] = scores.get(doc, 0.0) + 1 / (self.rrf_k + len(ranked))
        parts = {doc: chunks[:1] for doc, chunks in found.items()}
        for doc in scores:
            release = release_version(doc)
            if release and any(same_line(release, v) for v in versions):
                scores[doc] += 1.0   # more than any fused score (at most 2 / (rrf_k + 1))
                parts[doc] += [c for c in found[doc][1:] if _release_highlight(c)]
        if _LICENSE.search(query):
            for repo in names:
                try:
                    found_licence = self._post(LICENSE_QUERY, 1, [repo], doc_type="readme")
                except Exception as e:   # an extra search: its failure leaves the results as they are
                    log.warning("licence search failed for %s: %s: %s", repo, type(e).__name__, e)
                    continue
                for chunk in found_licence:
                    doc = document_id(chunk)
                    scores[doc] = scores.get(doc, 0.0) + 0.5   # above fused scores, below a named version
                    parts[doc] = [chunk] + parts.get(doc, [])
        order = sorted(scores, key=lambda doc: scores[doc], reverse=True)
        return [_join(parts[doc][:self.max_parts]) for doc in order[:k]]


# ---------- repositories and versions a question names ----------

LICENSE_QUERY = "license open source licensing terms"
_LICENSE = re.compile(r"licen[cs]|open[- ]?source|\b(?:bsl|sspl|a?gpl|lgpl|mit|apache)\b", re.I)
_NAME_WORD = re.compile(r"[a-z0-9][a-z0-9._-]*[a-z0-9]")
_VERSION = re.compile(r"(?<![\w.])v?(\d+(?:\.\d+)+|\d+\.x)(?!\w)", re.I)


def _plain(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def named_repos(question: str, repos: list[str], n: int = 3) -> list[str]:
    """The tracked repositories a question names, best match first: the repository name as written
    ("polars", "node-red"), the name without punctuation ("yugabytedb"), or the owner ("cockroachdb").
    Names shorter than 3 characters are ignored."""
    words = set(_NAME_WORD.findall(question.lower()))
    words |= {_plain(w) for w in words}
    best: dict[str, tuple[int, int]] = {}
    for repo in repos:
        owner, _, name = repo.lower().partition("/")
        for alias, strength in ((name, 3), (_plain(name), 2), (owner, 1), (_plain(owner), 1)):
            if len(alias) >= 3 and alias in words:
                best[repo] = max(best.get(repo, (0, 0)), (strength, len(alias)))
    return sorted(best, key=lambda repo: best[repo], reverse=True)[:n]


def question_versions(question: str) -> list[str]:
    """Version numbers in a question: "2.0", "v0.32" -> "0.32", "28.x" -> "28"."""
    return [v.lower().removesuffix(".x") for v in _VERSION.findall(question)]


def release_version(doc_id: str) -> str | None:
    """The version of a release note from its id "gh_release:<repo id>:<tag>": "py-2.0.0" -> "2.0.0",
    "v3_4_12" -> "3.4.12"; None for other documents."""
    if not doc_id.startswith("gh_release:"):
        return None
    m = re.search(r"\d+(?:[._]\d+)*", doc_id.rsplit(":", 1)[-1])
    return m.group().replace("_", ".") if m else None


def _release_highlight(chunk: Chunk) -> bool:
    """A release-note chunk worth adding to the best one: its "Breaking changes" section or its start."""
    return "breaking" in (chunk.metadata.get("section") or "").lower() or chunk.metadata.get("chunk_index") == 0


def _join(chunks: list[Chunk]) -> Chunk:
    """Several chunks of one document as one, in the given order (id and fields of the first)."""
    once: dict[str, Chunk] = {}
    for c in chunks:
        once.setdefault(c.id, c)                  # each chunk once, at its first place
    chunks = list(once.values())
    if len(chunks) == 1:
        return chunks[0]
    return chunks[0].model_copy(update={
        "text": "\n\n".join(c.text for c in chunks),
        "metadata": {**chunks[0].metadata, "sections": [c.metadata.get("section") for c in chunks]}})


def same_line(release: str, version: str) -> bool:
    """Whether a release belongs to the version a question names: "2.0.0" and "2.0.1" are in "2.0"."""
    return release == version or release.startswith(version + ".")


def tracked_repos(path: Path | str | None = None) -> Callable[[], list[str]]:
    """A function returning the repositories in the metrics database (repos.repo_name), read on first use:
    on Cloud Run the database is downloaded after the retriever is built. It raises until the file exists."""
    names: list[str] = []

    def load() -> list[str]:
        if not names:
            from . import sqlguard
            con = sqlguard.connect_readonly(path or sqlguard.DB_PATH)
            try:
                names.extend(r[0] for r in con.execute("SELECT repo_name FROM repos").fetchall())
            finally:
                con.close()
        return names
    return load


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
            picked = self._with_opening(doc, picked)
            for chunk in picked:
                merged.append(chunk.model_copy(update={
                    "score": round(scores[doc], 5),
                    "metadata": {**chunk.metadata, "retrievers": found_by[doc]}}))
        return merged[:k]


    def _with_opening(self, doc: str, picked: list[Chunk]) -> list[Chunk]:
        """A README answered by a later chunk also gets its opening, in front of the first picked chunk.

        Vector search ranks a README's FAQ sections ("Is uv ready for production?") above its opening for a
        short question such as "What is uv?", and one chunk per document leaves the opening out, so the
        planner saw nothing that says what the project is. The opening is the start of the whole document,
        which the keyword side holds for every document, cut to OPENING_CHARS. Only the text changes: the
        ranking, the ids and so Hit@k stay as they were. Nothing is added when a picked chunk is the opening
        (chunk_index 0) or its index is unknown, for other document types, or when the start cannot be read.
        """
        first = picked[0]
        if first.metadata.get("doc_type") != "readme":
            return picked
        if any(not isinstance(c.metadata.get("chunk_index"), int) or c.metadata["chunk_index"] == 0
               for c in picked):
            return picked
        lookup = getattr(self.keyword, "document", None)
        try:
            start = lookup(doc) if lookup is not None else None
        except Exception as e:   # the opening is extra: without it the chunk is returned as before
            log.warning("opening of %s unavailable: %s: %s", doc, type(e).__name__, e)
            return picked
        if start is None or not start.text.strip():
            return picked
        opening = _clip(start.text, OPENING_CHARS)
        joined = first.model_copy(update={"text": f"{opening}\n\n{first.text}",
                                          "metadata": {**first.metadata, "opening": True}})
        return [joined, *picked[1:]]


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
        return HttpRetriever(url, repos=tracked_repos())
    if kind == "hybrid":
        url = os.environ.get("FOMO_RETRIEVER_URL")
        if not url:
            raise ValueError("FOMO_RETRIEVER=hybrid needs FOMO_RETRIEVER_URL (the RAG service)")
        return HybridRetriever(CorpusRetriever(os.environ.get("FOMO_CORPUS_DIR") or "data"),
                               HttpRetriever(url, repos=tracked_repos()),
                               weights=hybrid_weights(os.environ.get("FOMO_HYBRID_WEIGHTS")))
    raise ValueError(f"unknown FOMO_RETRIEVER {kind!r} (none | fake | corpus | rag | http | hybrid)")
