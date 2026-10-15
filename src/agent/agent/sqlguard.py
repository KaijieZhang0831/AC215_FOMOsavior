"""Deterministic SQL guard + read-only execution.

Two layers: (1) a static check that the query is a single SELECT/WITH statement,
(2) a DuckDB connection opened read-only with external file/network access off,
so even a query that slips past (1) cannot write or read outside the database.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

import duckdb

DB_PATH = Path(os.environ.get("FOMO_DB_PATH", "data/fomo.duckdb"))
MAX_ROWS = 1000

_FORBIDDEN = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|CREATE|ALTER|ATTACH|DETACH|COPY|EXPORT|IMPORT|"
    r"INSTALL|LOAD|PRAGMA|SET|RESET|CALL|CHECKPOINT|VACUUM)\b", re.IGNORECASE)
_COMMENTS = re.compile(r"--[^\n]*|/\*.*?\*/", re.DOTALL)


class UnsafeSQL(ValueError):
    pass


def check(sql: str) -> str:
    """Return the cleaned SQL or raise UnsafeSQL."""
    s = _COMMENTS.sub(" ", sql or "").strip().rstrip(";").strip()
    if not s:
        raise UnsafeSQL("empty query")
    if ";" in s:
        raise UnsafeSQL("multiple statements are not allowed")
    if not re.match(r"(?is)^(SELECT|WITH)\b", s):
        raise UnsafeSQL("only SELECT / WITH queries are allowed")
    m = _FORBIDDEN.search(s)
    if m:
        raise UnsafeSQL(f"forbidden keyword: {m.group(1).upper()}")
    return s


@dataclass
class Result:
    columns: list[str] = field(default_factory=list)
    rows: list[tuple] = field(default_factory=list)
    truncated: bool = False


def connect_readonly(path: Path | str = DB_PATH) -> duckdb.DuckDBPyConnection:
    return duckdb.connect(str(path), read_only=True, config={"enable_external_access": False})


def run(con: duckdb.DuckDBPyConnection, sql: str) -> Result:
    cur = con.execute(check(sql))
    cols = [d[0] for d in cur.description]
    rows = cur.fetchmany(MAX_ROWS + 1)
    return Result(cols, [tuple(r) for r in rows[:MAX_ROWS]], truncated=len(rows) > MAX_ROWS)
