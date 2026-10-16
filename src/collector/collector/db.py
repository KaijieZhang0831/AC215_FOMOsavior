"""DuckDB connection + schema setup.

DuckDB allows only one writer process at a time, so the collector runs as a
batch job (start -> collect -> exit) rather than a long-running service.
"""
from __future__ import annotations

import os
from importlib import resources
from pathlib import Path

import duckdb

DB_PATH = Path(os.environ.get("FOMO_DB_PATH", "data/fomo.duckdb"))


def connect(path: Path | str = DB_PATH) -> duckdb.DuckDBPyConnection:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(path))
    init_schema(con)
    return con


def init_schema(con: duckdb.DuckDBPyConnection) -> None:
    sql = resources.files("collector").joinpath("schema.sql").read_text()
    con.execute(sql)
