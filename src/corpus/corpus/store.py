"""Versioned document store: build a Doc from raw text and upsert it.

upsert_doc returns "new", "changed" or "unchanged". A changed doc closes the old
version (valid_to) and inserts a new row; an unchanged one touches nothing.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import duckdb

from .clean import clean_md, guess_lang

MIN_CHARS = 80  # shorter than this is not worth indexing (empty READMEs, "see changelog" releases)


@dataclass
class RepoRef:
    repo_id: int
    repo_name: str
    domain: str


@dataclass
class Doc:
    doc_id: str
    doc_type: str
    source: str
    source_url: str | None
    repo: RepoRef | None
    title: str | None
    text: str
    event_time: datetime | None
    fetch_id: str | None = None
    meta: dict = field(default_factory=dict)

    @property
    def content_hash(self) -> str:
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()


def make_doc(doc_id, doc_type, source, source_url, repo, title, raw_text, event_time,
             fetch_id=None, meta=None) -> Doc | None:
    text = clean_md(raw_text or "")
    if len(text) < MIN_CHARS:
        return None
    return Doc(doc_id, doc_type, source, source_url, repo, title, text, event_time, fetch_id, meta or {})


def upsert_doc(con: duckdb.DuckDBPyConnection, d: Doc, now: datetime) -> str:
    cur = con.execute("SELECT content_hash, valid_from FROM doc WHERE doc_id = ? AND valid_to IS NULL",
                      [d.doc_id]).fetchone()
    if cur and cur[0] == d.content_hash:
        return "unchanged"
    if cur:
        con.execute("UPDATE doc SET valid_to = ? WHERE doc_id = ? AND valid_from = ?", [now, d.doc_id, cur[1]])
        if cur[1] >= now:  # two versions inside one second: keep the primary key unique
            now = cur[1].replace(microsecond=0) + timedelta(seconds=1)
    con.execute(
        "INSERT INTO doc (doc_id, doc_type, source, source_url, repo_id, repo_name, domain, title, text, lang, "
        "n_chars, event_time, valid_from, valid_to, content_hash, fetch_id, meta) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?)",
        [d.doc_id, d.doc_type, d.source, d.source_url,
         d.repo.repo_id if d.repo else None, d.repo.repo_name if d.repo else None, d.repo.domain if d.repo else None,
         d.title, d.text, guess_lang(d.text), len(d.text), d.event_time, now, d.content_hash, d.fetch_id,
         json.dumps(d.meta, ensure_ascii=False, default=str)])
    return "changed" if cur else "new"


class Counts(dict):
    """{"new": n, "changed": n, "unchanged": n}; add() tallies an upsert result."""

    def __init__(self):
        super().__init__(new=0, changed=0, unchanged=0)

    def add(self, result: str) -> None:
        self[result] += 1

    def merge(self, other: dict) -> None:
        for k in ("new", "changed", "unchanged"):
            self[k] += other.get(k, 0)
