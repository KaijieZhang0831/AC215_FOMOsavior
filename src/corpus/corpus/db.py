"""DuckDB connection + schema setup.

The corpus owns data/corpus.duckdb (its only writer); the agent reads data/fomo.duckdb,
a metrics database the corpus exports from these tables (metrics_db.py). Both run as batch jobs.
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
