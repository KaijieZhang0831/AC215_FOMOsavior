"""Which documents go into the vector index.

The published corpus keeps every release note of every repository: 78,702 of its 80,863 documents on
2026-10-28, a median of 47 per repository. Indexing all of them gives 445,116 chunks, about 4.5 GB on
disk, more than the retrieval service can hold (a Cloud Run container keeps its files in memory). Questions
are about what a project is and what changed recently, so the index keeps

    every README and every Hacker News story
    the `latest_releases` most recent release notes of each repository

`latest_releases=None` keeps everything, which is what a local index over a small corpus wants.
"""
from __future__ import annotations

from collections import defaultdict

RELEASE_NOTE = "release_note"


def _recency(doc: dict) -> tuple[str, str]:
    """Newest first: by event time (ISO text sorts by date), then by id so the order never depends on input order."""
    return (str(doc.get("event_time") or ""), str(doc.get("doc_id") or ""))


def select_documents(documents: list[dict], latest_releases: int | None = None) -> list[dict]:
    """The documents to index, in their original order."""
    if latest_releases is None:
        return list(documents)
    if latest_releases < 0:
        raise ValueError("latest_releases must be 0 or more")
    by_repo: dict[str, list[dict]] = defaultdict(list)
    for doc in documents:
        if doc.get("doc_type") == RELEASE_NOTE:
            by_repo[str(doc.get("repo_name") or "")].append(doc)
    keep = set()
    for releases in by_repo.values():
        newest = sorted(releases, key=_recency, reverse=True)[:latest_releases]
        keep.update(id(doc) for doc in newest)
    return [doc for doc in documents if doc.get("doc_type") != RELEASE_NOTE or id(doc) in keep]


def summary(documents: list[dict]) -> dict[str, int]:
    """How many documents of each type, for logs and the index manifest."""
    counts: dict[str, int] = defaultdict(int)
    for doc in documents:
        counts[str(doc.get("doc_type") or "unknown")] += 1
    return dict(sorted(counts.items()))
