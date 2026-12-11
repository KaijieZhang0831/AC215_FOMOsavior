"""Query the vector store: question -> the closest chunks, with the document each one came from.

    retrieve("what changed in recent ollama releases", top_k=3, doc_type="release_note")

Each result is a dict:

    text, source, section, distance      the chunk, the document's origin (github | hn), its Markdown
                                         heading and the cosine distance (lower = closer)
    doc_id, doc_type, title, source_url, repo_id, repo_name, domain, event_time, content_hash, chunk_index
                                         the document fields stored with every chunk (index.py)

The agent maps these onto its Chunk contract (src/agent/agent/retrieval.py, to_chunk): title,
link and repository of a citation come from the document fields. Results from an index built
before those fields were stored simply lack them.

Filters narrow the search to chunks whose metadata matches exactly, before ranking:

    doc_type    "readme" | "release_note" | "hn_story", or a list of them
    repo_name   "owner/name" (as GitHub spells it), or a list
    domain      an area from config/areas.yaml, or a list
"""
from __future__ import annotations

from typing import Iterable

from chromadb.api.models.Collection import Collection

from rag.store import get_collection

# document fields index.py stores next to every chunk; passed on when present
DOCUMENT_FIELDS = ("doc_id", "doc_type", "title", "source_url", "repo_id", "repo_name", "domain",
                   "event_time", "content_hash", "chunk_index")
FILTER_FIELDS = ("doc_type", "repo_name", "domain")

Filter = str | Iterable[str] | None


def build_where(doc_type: Filter = None, repo_name: Filter = None, domain: Filter = None) -> dict | None:
    """The Chroma `where` clause for the given filters; None when there is nothing to filter on."""
    conditions = []
    for field, value in zip(FILTER_FIELDS, (doc_type, repo_name, domain)):
        values = [value] if isinstance(value, str) else list(value or [])
        values = [v for v in values if v]
        if len(values) == 1:
            conditions.append({field: values[0]})
        elif values:
            conditions.append({field: {"$in": values}})
    if not conditions:
        return None
    return conditions[0] if len(conditions) == 1 else {"$and": conditions}


def retrieve(
    query: str,
    top_k: int = 3,
    *,
    doc_type: Filter = None,
    repo_name: Filter = None,
    domain: Filter = None,
    collection: Collection | None = None,
) -> list[dict]:
    """The `top_k` chunks closest to `query`, closest first.

    `collection` lets a long-running caller (the HTTP service) open the store once and reuse it;
    without it the store is opened for this call, as the CLI does.
    """
    collection = collection if collection is not None else get_collection()

    results = collection.query(
        query_texts=[query],
        n_results=top_k,
        where=build_where(doc_type, repo_name, domain),
        include=[
            "documents",
            "metadatas",
            "distances",
        ],
    )

    retrieved = []

    documents = results["documents"][0]
    metadatas = results["metadatas"][0]
    distances = results["distances"][0]

    for document, metadata, distance in zip(
        documents,
        metadatas,
        distances,
    ):
        metadata = metadata or {}
        item = {
            "text": document,
            "source": metadata.get("source", ""),
            "section": metadata.get("section", ""),
            "distance": float(distance),
        }
        item.update({field: metadata[field] for field in DOCUMENT_FIELDS if field in metadata})
        retrieved.append(item)

    return retrieved


def format_context(results: list[dict]) -> str:
    pieces = []

    for i, result in enumerate(results, start=1):
        pieces.append(
            f"[Context {i}]\n"
            f"Source: {result['source']}\n"
            f"Section: {result['section']}\n"
            f"{result['text']}"
        )

    return "\n\n".join(pieces)
