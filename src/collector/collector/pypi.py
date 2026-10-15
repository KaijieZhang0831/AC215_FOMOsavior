"""Daily PyPI downloads (without mirrors) from pypistats.org.

pypistats keeps ~180 days of history. For longer history use the BigQuery
dataset bigquery-public-data.pypi.file_downloads (TODO, costs money per scan).
Counts after 2026-08-24 exclude metadata requests -- see data_breaks.
"""
from __future__ import annotations

import duckdb
import requests

PYPISTATS = "https://pypistats.org/api/packages/{package}/overall"


def collect_pypi(con: duckdb.DuckDBPyConnection, package: str,
                 session: requests.Session | None = None) -> int:
    s = session or requests.Session()
    r = s.get(PYPISTATS.format(package=package), params={"mirrors": "false"}, timeout=30)
    r.raise_for_status()
    rows = [(package, d["date"], d["downloads"]) for d in r.json().get("data", [])
            if d.get("category") == "without_mirrors"]
    for row in rows:
        con.execute(
            "INSERT INTO pypi_daily_downloads VALUES (?, CAST(? AS DATE), ?) "
            "ON CONFLICT (package, date) DO UPDATE SET downloads = excluded.downloads", list(row))
    return len(rows)


def link_package(con: duckdb.DuckDBPyConnection, package: str, full_name: str) -> bool:
    """Map a PyPI package to the repo_id of an already-collected repo."""
    row = con.execute("SELECT repo_id FROM repo_aliases WHERE name = lower(?) "
                      "UNION SELECT repo_id FROM repo_meta WHERE lower(repo_name) = lower(?)",
                      [full_name, full_name]).fetchone()
    if not row:
        return False
    con.execute("INSERT INTO packages VALUES (?, ?) ON CONFLICT (package) DO UPDATE "
                "SET repo_id = excluded.repo_id", [package, row[0]])
    return True
