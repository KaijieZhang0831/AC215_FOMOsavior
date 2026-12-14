"""Data contracts between the agent and the rest of the system.

  Chunk          what retrieval (RAG) hands the agent           <- data pipeline / RAG
  AskRequest     what a client sends to POST /ask               <- frontend
  AgentResponse  what the agent returns (CLI --json, POST /ask) -> frontend, evaluation

Change these only together with the people on the other side; FastAPI publishes
them as JSON Schema at /docs, and examples/ has one sample response per behavior.
"""
from __future__ import annotations

import math
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field

# answer: fully answered | partial: answered what the data supports, says what it can't
# clarify: asks the user one question | refuse: the data can't answer | error: something broke
Behavior = Literal["answer", "partial", "clarify", "refuse", "error"]


class Chunk(BaseModel):
    """One retrieved piece of text, e.g. part of a README, an HN story or a docs page."""
    id: str                               # stable id, cited by the LLM in context_ids
    text: str
    source: str                           # e.g. "github_readme", "hn_story", "docs"
    title: str | None = None
    url: str | None = None
    repo: str | None = None               # owner/name when the chunk is about one repo
    score: float | None = None            # retrieval score, higher = more relevant
    metadata: dict[str, Any] = Field(default_factory=dict)


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    session_id: str | None = None         # reuse the id from the last response to keep context


class FeedbackRequest(BaseModel):
    """Was the answer of this session helpful? A comment only when it was not (the page asks for one then)."""
    session_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    helpful: bool
    comment: str = Field(default="", max_length=500)


class Table(BaseModel):
    columns: list[str]
    rows: list[list[Any]]                 # JSON values: dates as ISO strings, decimals as floats
    truncated: bool = False               # more rows than sqlguard.MAX_ROWS


class DataWindow(BaseModel):
    start: str | None = None              # first and last day with data in the database
    end: str | None = None


class Trace(BaseModel):
    model: str = ""
    llm_calls: int = 0
    sql_attempts: int = 0
    retrieved_ids: list[str] = Field(default_factory=list)
    retrieval_error: str | None = None
    answer_error: str | None = None       # why the answer text is a written-out result instead of the LLM's
    latency_ms: int = 0
    # time per step: retrieve, schema (DB context for the prompt), plan / retry / answer (LLM calls), query (SQL;
    # for a fixed query also finding it)
    steps_ms: dict[str, int] = Field(default_factory=dict)
    # "planner", or the fixed query that answered without retrieval and planner (agent/fastpath.py):
    # "area_ranking", "language_ranking" or "area_count"
    route: str = "planner"


class AgentResponse(BaseModel):
    session_id: str
    question: str
    behavior: Behavior
    answer: str                           # text to show: answer, clarifying question, refusal reason or error
    definition: str = ""                  # metric definition and time window the answer used
    sql: str = ""                         # the query that produced `table`
    table: Table | None = None
    sources: list[Chunk] = Field(default_factory=list)  # retrieved chunks the answer relied on
    data_window: DataWindow = Field(default_factory=DataWindow)
    error: str | None = None
    trace: Trace = Field(default_factory=Trace)


def jsonable(v: Any) -> Any:
    """Turn a DuckDB value into a JSON value (midnight timestamps become dates, like evaluate._norm)."""
    if v is None or isinstance(v, (bool, int, str)):
        return v
    if isinstance(v, float):
        return v if math.isfinite(v) else None
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, datetime):
        return v.date().isoformat() if v.time() == time.min else v.isoformat()
    if isinstance(v, date):
        return v.isoformat()
    return str(v)
