"""What the LLM is told about the database: only the semantic-layer views, with
metric definitions. Raw tables (repo_events, repo_snapshots, ...) stay hidden.
"""
from __future__ import annotations

from datetime import timedelta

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
    "repo_trends": "The only source for 'what is hot / trending / gained the most stars recently' questions. One "
                   "row per repo and area from the corpus's daily ranking: stars_30d = stars gained in the last 30 "
                   "days (GitHub star history) as of measured_at; burst = most of them arrived on one day, treat "
                   "with care; description = the project's one-line GitHub description (select it to say what a "
                   "project is). status: hot = found by the area's search and ranked (rank 1..N among those); "
                   "seed = a core project the area always tracks, never ranked (rank NULL) even when it gains the "
                   "most; retained = was hot within the past year, its stars_30d is from then. So keep status IN "
                   "('hot', 'seed'), rank by stars_30d (not rank), and take one row per repo across areas.",
}


METRIC_COLUMNS = ("stars_new", "forks_new", "pushes", "prs_merged", "releases")  # of repo_daily_metrics
STAR_GAP_DAYS = 7   # star history starting more than this after the data window's start gets its own note


def star_history_start(con: duckdb.DuckDBPyConnection):
    """First day of the latest unbroken run of measured daily star changes, or None.

    stars_new comes from day-to-day star snapshots (repo_stars_daily; NULL on a repo's first snapshot day and
    after a gap in the snapshots). repo_daily_metrics fills days without a snapshot with 0, so before snapshots
    began a window of stars_new sums to 0 instead of "not measured": the 2026-10-28 export has activity from
    March but stars only from 2026-10-23. A gap of more than STAR_GAP_DAYS between measured days (collection
    paused, e.g. 2026-10-20 to 2026-12-13) reads as 0 the same way, so the run after the last such gap counts.
    Raw table, read only to find that date; None for databases without it.
    """
    try:
        return con.execute("""
            WITH d AS (SELECT DISTINCT date FROM repo_stars_daily WHERE stars_new IS NOT NULL),
                 g AS (SELECT date, date - lag(date) OVER (ORDER BY date) AS gap FROM d)
            SELECT coalesce(max(date) FILTER (WHERE gap > ?), min(date)) FROM g""", [STAR_GAP_DAYS]).fetchone()[0]
    except duckdb.Error:
        return None


def describe(con: duckdb.DuckDBPyConnection) -> str:
    parts, present, missing = [], set(), []
    for name, doc in VIEWS.items():
        cols = con.execute(
            "SELECT column_name, data_type FROM information_schema.columns "
            "WHERE table_name = ? ORDER BY ordinal_position", [name]).fetchall()
        if not cols:
            continue  # not in this database
        present.add(name)
        col_s = ", ".join(f"{c} {t}" for c, t in cols)
        parts.append(f"- {name}({col_s})\n  {doc}")
        if con.execute(f"SELECT 1 FROM {name} LIMIT 1").fetchone() is None:
            missing.append(name)
            continue
        # a column with no value in any row, e.g. repos.created_at in the corpus export
        counts = con.execute("SELECT " + ", ".join(f'count("{c}")' for c, _ in cols) + f" FROM {name}").fetchone()
        missing += [f"{name}.{c}" for (c, _), n in zip(cols, counts) if n == 0]
    if "repo_daily_metrics" in present and "repo_daily_metrics" not in missing:
        seen = con.execute("SELECT " + ", ".join(f"bool_or({c} <> 0)" for c in METRIC_COLUMNS) +
                           " FROM repo_daily_metrics").fetchone()
        missing += [f"repo_daily_metrics.{c}" for c, s in zip(METRIC_COLUMNS, seen) if not s]
    # a metric the data source does not collect (yet) would otherwise read as 0, NULL or "no rows"
    if missing:
        parts.append("Not collected in this database (no rows, or NULL or 0 on every row): " + ", ".join(missing) +
                     ". Refuse questions that need them and say they are not collected; never report them as 0.")
    if "repo_daily_metrics.stars_new" in missing and "repo_trends" in present:
        parts.append("Daily star counts are not collected, but stars gained recently are: for stars gained in the past "
                     "30 days (or 'recently', 'this month', 'trending') use repo_trends.stars_30d and say it covers the 30 "
                     "days to its measured_at; for a shorter window (e.g. last week) say daily star counts are not available.")
    # stars_new reads 0 (not NULL) on days before star snapshots began, so a sum over them looks like "no stars"
    start, star_start = data_window(con)[0], star_history_start(con)
    if start and star_start and star_start > start + timedelta(days=STAR_GAP_DAYS) and \
            "repo_daily_metrics.stars_new" not in missing:
        parts.append(f"repo_daily_metrics.stars_new is only measured from {star_start} (daily star snapshots began "
                     f"then); on every earlier day it reads 0 because nothing was measured, not because nobody starred. "
                     f"For stars gained in a window that starts before {star_start}, use repo_trends.stars_30d (the 30 "
                     f"days to its measured_at) or answer partially and say daily star counts start {star_start}; never "
                     f"sum stars_new over earlier days or report them as 0.")
    # domains come from the data (the corpus's areas), not from code
    domains = [r[0] for r in con.execute("SELECT DISTINCT domain FROM repos ORDER BY 1").fetchall()]
    parts.append("Domains in the database (repos.domain): " + (", ".join(domains) or "(none yet)") +
                 ". Repos outside these are not in the database.")
    breaks = con.execute("SELECT source, metric, break_date, note FROM data_breaks").fetchall()
    parts.append("Known data breaks:\n" + "\n".join(f"  * {s}.{m} on {d}: {n}" for s, m, d, n in breaks))
    return "\n".join(parts)


def data_window(con: duckdb.DuckDBPyConnection) -> tuple:
    """(start, end) of the data, (None, None) before the first export.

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
