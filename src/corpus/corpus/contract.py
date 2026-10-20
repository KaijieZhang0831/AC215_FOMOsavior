"""The contract for a published document (pydantic, as in lecture 9): bad records do not leave the pipeline.

`publish` validates every current document against DocRecord before writing docs.jsonl; records that
fail are counted as a metric and kept out of the file.
"""
from __future__ import annotations

import hashlib
import re
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, ValidationError, model_validator

from .clean import has_html_residue

MIN_CHARS = 80
_DOC_ID = re.compile(r"^(gh_readme:\d+|gh_release:\d+:.+|hn_story:\d+)$")
_REPO = re.compile(r"^[\w.-]+/[\w.-]+$")


class DocRecord(BaseModel):
    doc_id: str
    doc_type: Literal["readme", "release_note", "hn_story"]
    source: Literal["github", "hn"]
    source_url: str | None
    repo_id: int
    repo_name: str
    domain: str = Field(min_length=1)
    title: str | None
    text: str = Field(min_length=MIN_CHARS)
    lang: str = Field(min_length=2, max_length=5)
    n_chars: int
    event_time: datetime | None
    valid_from: datetime
    valid_to: datetime | None
    content_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    fetch_id: str | None
    meta: dict

    @model_validator(mode="after")
    def _consistent(self):
        if not _DOC_ID.match(self.doc_id):
            raise ValueError(f"doc_id {self.doc_id!r} has an unknown shape")
        if not _REPO.match(self.repo_name):
            raise ValueError(f"repo_name {self.repo_name!r} is not owner/name")
        if self.n_chars != len(self.text):
            raise ValueError(f"n_chars {self.n_chars} != len(text) {len(self.text)}")
        if hashlib.sha256(self.text.encode("utf-8")).hexdigest() != self.content_hash:
            raise ValueError("content_hash does not match text")
        if self.event_time and self.event_time > self.valid_from.replace(year=self.valid_from.year + 1):
            raise ValueError("event_time is more than a year after it was observed")
        if has_html_residue(self.text):
            raise ValueError("text still contains an HTML tag or comment")
        return self


def validate(record: dict) -> str | None:
    """Return None when the record satisfies the contract, else a one-line reason."""
    try:
        DocRecord.model_validate(record)
        return None
    except ValidationError as e:
        first = e.errors()[0]
        return f"{'.'.join(str(x) for x in first['loc']) or 'record'}: {first['msg']}"
