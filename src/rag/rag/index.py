from __future__ import annotations

from pathlib import Path

from rag.chunker import chunk_markdown
from rag.store import get_collection


def build_index(
    knowledge_dir: str = "knowledge",
    chunk_size: int = 800,
    overlap: int = 100,
) -> int:

    directory = Path(knowledge_dir)

    if not directory.exists():
        raise FileNotFoundError(
            f"Knowledge directory not found: {directory}"
        )

    collection = get_collection()

    total = 0

    for path in sorted(directory.glob("*.md")):
        text = path.read_text(encoding="utf-8")

        chunks = chunk_markdown(
            text=text,
            source=path.name,
            chunk_size=chunk_size,
            overlap=overlap,
        )

        if not chunks:
            continue

        collection.upsert(
            ids=[chunk.chunk_id for chunk in chunks],
            documents=[chunk.text for chunk in chunks],
            metadatas=[
                {
                    "source": chunk.source,
                    "section": chunk.section,
                }
                for chunk in chunks
            ],
        )

        total += len(chunks)

    return total