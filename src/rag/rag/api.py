"""HTTP retrieval service: the vector store behind an API, so the agent can call it as a service.

  POST /retrieve   {"query": "...", "k": 5, "doc_type": ..., "repo_name": ..., "domain": ...}
                   -> {"chunks": [...], "took_ms": 12}
  GET  /health     whether the index is loaded and how many chunks it holds
  GET  /docs       interactive docs with the JSON schemas

This is the service the agent's HttpRetriever (src/agent/agent/retrieval.py) calls when
FOMO_RETRIEVER=http and FOMO_RETRIEVER_URL point at it: it posts {"query", "k"} and maps every
chunk onto the agent's Chunk contract (to_chunk). Chunks are returned exactly as retrieve()
produces them (retrieve.py), so the in-process retriever (FOMO_RETRIEVER=rag) and this service
hand the agent the same thing.

The store is opened once, when the app is created, and reused for every request. Every
/retrieve writes one log entry (request_fields; JSON on Cloud Run, see logs.py): how many
chunks came back, how close the best one is, how long the search took and which index
answered. The query text is not logged, only its length, so nothing a user types ends up in
the logs.
"""
from __future__ import annotations

import logging
import os
import time

from chromadb.api.models.Collection import Collection
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from rag.retrieve import FILTER_FIELDS, retrieve
from rag.store import COLLECTION_NAME, EMBEDDING_MODEL, get_chroma_path, get_collection

log = logging.getLogger("rag.api")

MAX_K = 50   # a prompt holds a handful of chunks; a larger k is a mistake, not a use case


def index_source() -> str:
    """Which index this process serves: the archive it downloaded at startup, or the local folder."""
    return os.environ.get("FOMO_RAG_INDEX_URI") or "local"


class RetrieveRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    k: int = Field(default=5, ge=1, le=MAX_K)                 # the agent asks for 5 (workflow.run)
    # optional exact-match filters, applied before ranking; one value or a list
    doc_type: str | list[str] | None = None                   # readme | release_note | hn_story
    repo_name: str | list[str] | None = None                  # owner/name, as GitHub spells it
    domain: str | list[str] | None = None                     # an area from config/areas.yaml


class RetrievedChunk(BaseModel):
    """One chunk as rag.retrieve.retrieve() returns it; document fields are absent for chunks
    indexed before they were stored."""
    model_config = ConfigDict(extra="allow")

    text: str
    source: str                                               # where the document came from: github | hn
    section: str                                              # the Markdown heading the chunk sits under
    distance: float                                           # cosine distance, lower = closer
    doc_id: str | None = None
    doc_type: str | None = None
    title: str | None = None
    source_url: str | None = None
    repo_name: str | None = None
    domain: str | None = None


class RetrieveResponse(BaseModel):
    chunks: list[RetrievedChunk]
    took_ms: int


def request_level(chunks: list[dict], error: str | None) -> int:
    """ERROR when the search failed, WARNING when it found nothing, INFO otherwise."""
    if error:
        return logging.ERROR
    return logging.INFO if chunks else logging.WARNING


def request_fields(req: RetrieveRequest, chunks: list[dict], took_ms: int, error: str | None = None) -> dict:
    """One structured log entry per /retrieve (jsonPayload on Cloud Logging)."""
    filters = {name: getattr(req, name) for name in FILTER_FIELDS if getattr(req, name)}
    return {"event": "retrieve", "k": req.k, "returned": len(chunks),
            "top_distance": round(chunks[0]["distance"], 4) if chunks else None,
            "latency_ms": took_ms, "query_chars": len(req.query), "filters": filters,
            "index": index_source(), "error": error}


def create_app(collection: Collection | None = None) -> FastAPI:
    """`collection` left as None opens the store named by FOMO_CHROMA_PATH (store.py)."""
    collection = collection if collection is not None else get_collection()
    app = FastAPI(title="FOMOsavior retrieval")

    @app.get("/health")
    def health() -> dict:
        chunks = collection.count()
        # "empty": the service is up but nothing has been indexed (or the wrong directory is mounted)
        return {"status": "ok" if chunks else "empty", "collection": COLLECTION_NAME, "chunks": chunks,
                "embedding": EMBEDDING_MODEL, "index_path": get_chroma_path(), "index": index_source()}

    @app.post("/retrieve", response_model=RetrieveResponse, response_model_exclude_none=True)
    def retrieve_chunks(req: RetrieveRequest) -> RetrieveResponse:
        started = time.monotonic()
        chunks: list[dict] = []
        error = None
        try:
            chunks = retrieve(req.query, top_k=req.k, doc_type=req.doc_type, repo_name=req.repo_name,
                              domain=req.domain, collection=collection)
        except Exception as e:   # the store or the embedding model failed: report it, keep serving
            error = f"{type(e).__name__}: {e}"
        took_ms = int((time.monotonic() - started) * 1000)
        log.log(request_level(chunks, error), "retrieve k=%d returned=%d took_ms=%d%s", req.k, len(chunks),
                took_ms, f" error={error!r}" if error else "",
                extra={"fields": request_fields(req, chunks, took_ms, error)})
        if error:
            # the agent treats a failed retrieval as "answer without context" (workflow.run), so say why
            raise HTTPException(status_code=503, detail=f"retrieval failed: {error}")
        return RetrieveResponse(chunks=chunks, took_ms=took_ms)

    return app
