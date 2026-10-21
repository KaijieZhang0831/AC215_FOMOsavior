"""Retrieval (RAG) interface the agent depends on.

Anything with a `retrieve(query, k) -> list[Chunk]` method works. Pick one with
FOMO_RETRIEVER:

  none (default)  no retrieved context
  fake            keyword match over sample chunks (data/fake_chunks.json, or FOMO_FAKE_CHUNKS)
  corpus          keyword match over what the corpus daemon (src/corpus) publishes in
                  FOMO_CORPUS_DIR (default data/): docs.jsonl (READMEs, release notes, HN
                  threads) and hot.json (each area's hot list), with area descriptions from
                  FOMO_AREAS (default config/areas.yaml)
  rag             the vector store in src/rag, in process (rag.retrieve.retrieve). Needs that
                  package: `uv run --project src/agent --with-editable src/rag ...`
  http            a RAG service at FOMO_RETRIEVER_URL:
                    POST {url}/retrieve  {"query": "...", "k": 5}  ->  {"chunks": [Chunk, ...]}

to_chunk() also reads the formats src/rag and src/corpus produce today, so they plug in
as they are.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import urllib.request
from importlib import resources
from pathlib import Path
from typing import Protocol

import yaml

from .contracts import Chunk

MAX_CHARS = 1500     # longest chunk text sent to the LLM (READMEs can be 50k characters)
HOT_LIST_TOP = 10    # projects per area in a hot-list chunk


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


def hot_list_chunks(published: dict, descriptions: dict[str, str] | None = None,
                    top: int = HOT_LIST_TOP) -> list[Chunk]:
    """One chunk per area from the corpus daemon's hot.json ({"generated_at", "hot": {area: [...]}})."""
    when = published.get("generated_at")
    out = []
    for area, rows in (published.get("hot") or {}).items():
        lines = []
        for r in rows[:top]:
            desc = f" - {r['description']}" if r.get("description") else ""
            burst = "; star burst, treat with care" if r.get("burst") else ""
            lines.append(f"{r.get('rank') or '-'}. {r['repo_name']}{desc} "
                         f"({r.get('stars_30d')} stars in the last 30 days, {r.get('stars')} total{burst})")
        about = (descriptions or {}).get(area)
        text = (f"Hot list for area {area}{f' ({about})' if about else ''}, ranked by stars gained "
                f"in the last 30 days, as of {when}:\n" + "\n".join(lines))
        out.append(Chunk(id=f"hot:{area}", text=text, source="hot_list", title=f"Hot projects in {area}",
                         metadata={"area": area, "generated_at": when, "n_projects": len(rows)}))
    return out


# ---------- keyword retrieval (stand-in for vector search) ----------

_WORD = re.compile(r"[a-z0-9]+")


def _stem(w: str) -> str:
    return w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w


_STOP = {_stem(w) for w in (
    "a an and any are can did do does for from good have how i in is it its just many me most "
    "my of on or our past project right than that the there these this to us we what which who "
    "will with you").split()}
_HOT_WORDS = {_stem(w) for w in "hot hottest trending popular rising fastest growing took new now top".split()}


def _tokens(text: str) -> set[str]:
    return {_stem(w) for w in _WORD.findall(text.lower())} - _STOP


class KeywordRetriever:
    """Ranks chunks by the share of query words they contain. Questions about what is hot or
    trending get the matching area's hot list first."""

    def __init__(self, chunks: list[Chunk], name: str = "keyword"):
        self.name, self.chunks = name, chunks
        self._words = [_tokens(f"{c.title or ''} {c.repo or ''} {c.text}") for c in chunks]

    def retrieve(self, query: str, k: int = 5) -> list[Chunk]:
        q = _tokens(query)
        if not q:
            return []
        hot_query = bool(q & _HOT_WORDS)
        scored = []
        for c, words in zip(self.chunks, self._words):
            overlap = len(q & words)
            if overlap:
                score = overlap / len(q) + (0.5 if hot_query and c.source == "hot_list" else 0)
                scored.append(c.model_copy(update={"score": round(score, 3)}))
        scored.sort(key=lambda c: c.score, reverse=True)
        return scored[:k]


class FakeRetriever(KeywordRetriever):
    """Sample chunks until the real pipeline is available."""

    def __init__(self, path: Path | str | None = None):
        text = (Path(path).read_text() if path
                else resources.files("agent").joinpath("data/fake_chunks.json").read_text())
        super().__init__([to_chunk(c) for c in json.loads(text)], name="fake")


def _area_descriptions(path: Path | str) -> dict[str, str]:
    p = Path(path)
    if not p.exists():
        return {}
    areas = (yaml.safe_load(p.read_text(encoding="utf-8")) or {}).get("areas") or {}
    return {k: v.get("description", "") for k, v in areas.items() if isinstance(v, dict)}


class CorpusRetriever(KeywordRetriever):
    """Keyword search over the files the corpus daemon publishes (src/corpus/corpus/publish.py).

    Reads the published files, never the corpus database, as the corpus README asks.
    """

    def __init__(self, corpus_dir: Path | str = "data", areas: Path | str = "config/areas.yaml"):
        d = Path(corpus_dir)
        chunks: list[Chunk] = []
        if (d / "docs.jsonl").exists():
            with open(d / "docs.jsonl", encoding="utf-8") as f:
                chunks += [to_chunk(json.loads(line)) for line in f if line.strip()]
        if (d / "hot.json").exists():
            chunks += hot_list_chunks(json.loads((d / "hot.json").read_text(encoding="utf-8")),
                                      _area_descriptions(areas))
        if not chunks:
            raise FileNotFoundError(f"no docs.jsonl or hot.json in {d}: run the corpus daemon first")
        super().__init__(chunks, name="corpus")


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


def get_retriever(kind: str | None = None) -> Retriever | None:
    kind = kind or os.environ.get("FOMO_RETRIEVER") or "none"
    if kind == "none":
        return None
    if kind == "fake":
        return FakeRetriever(os.environ.get("FOMO_FAKE_CHUNKS") or None)
    if kind == "corpus":
        return CorpusRetriever(os.environ.get("FOMO_CORPUS_DIR") or "data",
                               os.environ.get("FOMO_AREAS") or "config/areas.yaml")
    if kind == "rag":
        return RagRetriever()
    if kind == "http":
        url = os.environ.get("FOMO_RETRIEVER_URL")
        if not url:
            raise ValueError("FOMO_RETRIEVER=http needs FOMO_RETRIEVER_URL")
        return HttpRetriever(url)
    raise ValueError(f"unknown FOMO_RETRIEVER {kind!r} (none | fake | corpus | rag | http)")
