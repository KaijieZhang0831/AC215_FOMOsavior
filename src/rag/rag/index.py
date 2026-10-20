from __future__ import annotations

from rag.chunker import chunk_document
from rag.loader import load_jsonl
from rag.store import get_collection


def build_index(
    input_path: str = "../../data/docs.jsonl",
    chunk_size: int = 1200,
    overlap: int = 150,
) -> int:
    """
    Load cleaned documents produced by the collector,
    chunk them, and index them in Chroma.
    """

    documents = load_jsonl(input_path)

    collection = get_collection()

    total_chunks = 0

    for doc in documents:
        chunks = chunk_document(
            doc,
            chunk_size=chunk_size,
            overlap=overlap,
        )

        if not chunks:
            continue

        ids = []
        texts = []
        metadatas = []

        for i, chunk in enumerate(chunks):
            # Stable per document version and chunk position.
            chunk_id = (
                f"{doc['doc_id']}::"
                f"{doc['content_hash'][:12]}::"
                f"{i}"
            )

            # Include useful metadata in the text given to the
            # embedding model so retrieval understands repository,
            # domain, and document type.
            embedding_text = (
                f"Repository: {doc.get('repo_name', '')}\n"
                f"Domain: {doc.get('domain', '')}\n"
                f"Document type: {doc.get('doc_type', '')}\n"
                f"Title: {doc.get('title', '')}\n\n"
                f"{chunk.text}"
            )

            metadata = {
                "doc_id": str(doc["doc_id"]),
                "doc_type": str(doc.get("doc_type") or ""),
                "source": str(doc.get("source") or ""),
                "source_url": str(doc.get("source_url") or ""),
                "repo_id": int(doc["repo_id"]) if doc.get("repo_id") is not None else -1,
                "repo_name": str(doc.get("repo_name") or ""),
                "domain": str(doc.get("domain") or ""),
                "title": str(doc.get("title") or ""),
                "event_time": str(doc.get("event_time") or ""),
                "valid_from": str(doc.get("valid_from") or ""),
                "content_hash": str(doc.get("content_hash") or ""),
                "section": str(chunk.section),
                "chunk_index": i,
            }

            ids.append(chunk_id)
            texts.append(embedding_text)
            metadatas.append(metadata)

        collection.upsert(
            ids=ids,
            documents=texts,
            metadatas=metadatas,
        )

        total_chunks += len(chunks)

    return total_chunks