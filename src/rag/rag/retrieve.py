from __future__ import annotations

from rag.store import get_collection


def retrieve(
    query: str,
    top_k: int = 3,
) -> list[dict]:

    collection = get_collection()

    results = collection.query(
        query_texts=[query],
        n_results=top_k,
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
        retrieved.append(
            {
                "text": document,
                "source": metadata["source"],
                "section": metadata["section"],
                "distance": float(distance),
            }
        )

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