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
    "repo_trends": "Per repo and area: today's rank in the area's hot list (NULL = not in the top N), status "
                   "hot / seed / retained, stars_30d = stars gained in the last 30 days from GitHub's star history, "
                   "burst = most of them arrived on one day. Use it for 'what is hot / gained the most stars' questions.",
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
    """(start, end) of the data, (None, None) before the first collector run.

    GitHub activity counts from the day at least half of the repos have data: the events
    feed of a quiet repo can reach back years (pip's goes to 2022), and its oldest event
    would otherwise make the whole database look years deep. PyPI downloads count from
    their first day.
    """
    return con.execute("""
        WITH firsts AS (SELECT min(date) AS d FROM repo_daily_metrics GROUP BY repo_id)
        SELECT least((SELECT quantile_disc(d, 0.5) FROM firsts),
                     (SELECT min(date) FROM pypi_daily_downloads)),
               greatest((SELECT max(date) FROM repo_daily_metrics),
                        (SELECT max(date) FROM pypi_daily_downloads))""").fetchone()
