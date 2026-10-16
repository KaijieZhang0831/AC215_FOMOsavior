from __future__ import annotations

import hashlib
from dataclasses import dataclass


@dataclass
class Chunk:
    chunk_id: str
    text: str
    source: str
    section: str


def _make_id(source: str, section: str, start: int) -> str:
    raw = f"{source}|{section}|{start}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _split_long_text(
    text: str,
    source: str,
    section: str,
    chunk_size: int,
    overlap: int,
) -> list[Chunk]:
    chunks = []

    start = 0

    while start < len(text):
        end = min(start + chunk_size, len(text))

        chunk_text = text[start:end].strip()

        if chunk_text:
            chunks.append(
                Chunk(
                    chunk_id=_make_id(source, section, start),
                    text=chunk_text,
                    source=source,
                    section=section,
                )
            )

        if end == len(text):
            break

        start = end - overlap

    return chunks


def chunk_markdown(
    text: str,
    source: str,
    chunk_size: int = 800,
    overlap: int = 100,
) -> list[Chunk]:
    """
    Split Markdown by headings first, then split long sections
    using a sliding window.

    This keeps semantic sections together while preventing
    extremely large chunks.
    """

    if overlap >= chunk_size:
        raise ValueError("overlap must be smaller than chunk_size")

    sections = []

    current_heading = "Introduction"
    current_lines = []

    for line in text.splitlines():
        if line.startswith("#"):
            if current_lines:
                sections.append(
                    (
                        current_heading,
                        "\n".join(current_lines).strip(),
                    )
                )

            current_heading = line.lstrip("#").strip()
            current_lines = []
        else:
            current_lines.append(line)

    if current_lines:
        sections.append(
            (
                current_heading,
                "\n".join(current_lines).strip(),
            )
        )

    chunks = []

    for heading, body in sections:
        if not body:
            continue

        section_text = f"{heading}\n\n{body}"

        chunks.extend(
            _split_long_text(
                text=section_text,
                source=source,
                section=heading,
                chunk_size=chunk_size,
                overlap=overlap,
            )
        )

    return chunks


def chunk_document(
    doc: dict,
    chunk_size: int = 1200,
    overlap: int = 150,
) -> list[Chunk]:
    """
    Chunk one collector document while preserving its Markdown structure.

    README, release notes, and Hacker News stories all retain Markdown
    headings, so heading-aware chunking works naturally across doc types.
    """

    text = doc.get("text", "").strip()

    if not text:
        return []

    return chunk_markdown(
        text=text,
        source=doc["doc_id"],
        chunk_size=chunk_size,
        overlap=overlap,
    )