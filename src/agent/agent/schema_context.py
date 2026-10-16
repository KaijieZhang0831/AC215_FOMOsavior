"""What the LLM is told about the database: only the semantic-layer views, with
metric definitions. Raw tables (repo_events, repo_snapshots, ...) stay hidden.
"""
from __future__ import annotations

import duckdb

VIEWS = {
    "repos": "Latest known state of each tracked repo. stars_total/archived are as of column as_of.",
    "repo_daily_metrics": "One row per repo per day with data. stars_new/forks_new = change since "
                          "the previous snapshot day; pushes = PushEvents; prs_merged = merged PRs; "
                          "releases = published releases. Only covers days since collection started.",
    "hn_stories": "Hacker News stories linking to a repo. score = points at fetch time.",
    "packages": "PyPI package name -> repo_id.",
    "pypi_daily_downloads": "Daily PyPI downloads without mirrors.",
    "deps_dependents": "deps.dev dependents count per package per snapshot date.",
    "data_breaks": "Known measurement changes. Do not compare a metric across its break_date.",
}


def describe(con: duckdb.DuckDBPyConnection) -> str:
    parts = []
    for name, doc in VIEWS.items():
        cols = con.execute(
            "SELECT column_name, data_type FROM information_schema.columns "
            "WHERE table_name = ? ORDER BY ordinal_position", [name]).fetchall()
        col_s = ", ".join(f"{c} {t}" for c, t in cols)
        parts.append(f"- {name}({col_s})\n  {doc}")
    # domains come from the data (domains.yaml, or the corpus's areas via export-areas), not from code
    domains = [r[0] for r in con.execute("SELECT DISTINCT domain FROM repos ORDER BY 1").fetchall()]
    parts.append("Domains in the database (repos.domain): " + (", ".join(domains) or "(none yet)") +
                 ". Repos outside these are not in the database.")
    breaks = con.execute("SELECT source, metric, break_date, note FROM data_breaks").fetchall()
    parts.append("Known data breaks:\n" + "\n".join(f"  * {s}.{m} on {d}: {n}" for s, m, d, n in breaks))
    return "\n".join(parts)


def data_window(con: duckdb.DuckDBPyConnection) -> tuple:
    return con.execute("SELECT min(date), max(date) FROM repo_daily_metrics").fetchone()
