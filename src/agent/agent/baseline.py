"""Baseline agent: one LLM call -> SQL -> execute. No validation, no retries.

This is the comparison point from the proposal ("generates and executes SQL
without validation"). The full harness (clarification step, result validator,
data-break checks, refusal path) is built on top of this in MS3.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date
from typing import Callable

import duckdb

from . import sqlguard
from .content_filter import clean_names
from .schema_context import data_window, describe

PROMPT = """You answer questions about open-source projects by writing DuckDB SQL.

Database (query only these views):
{schema}

Data available from {start} to {end}. Treat {today} as "today"; "past N days" means
the N days ending the day before today.

Question: {question}

Reply with JSON only:
{{"behavior": "answer" | "clarify" | "refuse",
  "sql": "<one SELECT query, or empty if not answering>",
  "message": "<short explanation, the clarifying question, or the refusal reason>"}}
"""


@dataclass
class Answer:
    behavior: str
    sql: str = ""
    message: str = ""
    columns: list[str] = field(default_factory=list)
    rows: list[tuple] = field(default_factory=list)
    error: str | None = None
    definition: str = ""   # metric definition the agent stated (workflow agent)


def answer(question: str, con: duckdb.DuckDBPyConnection,
           llm: Callable[[str], str] | None = None, today: date | None = None) -> Answer:
    if llm is None:
        from .llm import complete as llm
    start, end = data_window(con)
    prompt = PROMPT.format(schema=describe(con), start=start, end=end,
                           today=today or date.today(), question=clean_names(question))
    raw = llm(prompt)
    try:
        out = json.loads(raw)
    except json.JSONDecodeError:
        return Answer("answer", error=f"LLM did not return JSON: {raw[:200]}")
    a = Answer(out.get("behavior", "answer"), out.get("sql", "") or "", out.get("message", ""))
    if a.behavior == "answer":
        try:
            res = sqlguard.run(con, a.sql)
            a.columns, a.rows = res.columns, res.rows
        except Exception as e:  # unsafe or failing SQL is a wrong answer, not a crash
            a.error = f"{type(e).__name__}: {e}"
    return a
