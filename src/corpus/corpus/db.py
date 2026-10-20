"""DuckDB connection + schema setup.

The corpus has its own file (data/corpus.duckdb) so it never competes with the
collector for DuckDB's single writer lock. Like the collector it runs as a batch job.
"""
from __future__ import annotations

import os
from importlib import resources
from pathlib import Path

import duckdb

DB_PATH = Path(os.environ.get("FOMO_CORPUS_DB_PATH", "data/corpus.duckdb"))


def connect(path: Path | str = DB_PATH) -> duckdb.DuckDBPyConnection:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(path))
    init_schema(con)
    return con


def init_schema(con: duckdb.DuckDBPyConnection) -> None:
    con.execute(resources.files("corpus").joinpath("schema.sql").read_text())
