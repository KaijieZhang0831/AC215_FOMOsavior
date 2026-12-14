"""What the LLM is told about the database: only the semantic-layer views, with
metric definitions. Raw tables (repo_events, repo_snapshots, ...) stay hidden.
"""
from __future__ import annotations

import re
from datetime import timedelta

import duckdb

from . import areas

VIEWS = {
    "repos": "Latest known state of each tracked repo. stars_total/archived are as of column as_of.",
    "repo_daily_metrics": "One row per repo per day with data. stars_new/forks_new = change since "
                          "the previous snapshot day; NULL (or, in older exports, 0) on a day without a "
                          "measurement, see the notes below; pushes = PushEvents; prs_merged = merged PRs; "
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


def measured_star_days(con: duckdb.DuckDBPyConnection) -> list[tuple]:
    """Runs (first, last) of days with a measured daily star change, oldest first; [] without repo_stars_daily.

    Exports since 2026-12-14 keep stars_new NULL on every day without a measurement (a gap in the snapshots, or a
    snapshot that is not one day after the previous one), so the measured days can be several separate runs."""
    try:
        days = [d for (d,) in con.execute(
            "SELECT date FROM repo_stars_daily WHERE stars_new IS NOT NULL GROUP BY 1 ORDER BY 1").fetchall()]
    except duckdb.Error:
        return []
    runs: list[tuple] = []
    for d in days:
        if runs and d == runs[-1][1] + timedelta(days=1):
            runs[-1] = (runs[-1][0], d)
        else:
            runs.append((d, d))
    return runs


def unmeasured_days_are_null(con: duckdb.DuckDBPyConnection) -> bool:
    """True when repo_daily_metrics keeps stars_new NULL on a day without a measurement (exports since
    2026-12-14); older exports fill those days with 0 and never hold a NULL. False without the view."""
    try:
        return bool(con.execute("SELECT count(*) FILTER (WHERE stars_new IS NULL) > 0 FROM repo_daily_metrics").fetchone()[0])
    except duckdb.Error:
        return False


def _spans(runs: list[tuple]) -> str:
    return ", ".join(str(a) if a == b else f"{a}..{b}" for a, b in runs)


_DAILY_STARS = re.compile(r"\bstars_new\b", re.IGNORECASE)


def star_coverage_note(con: duckdb.DuckDBPyConnection, sql: str) -> str:
    """For a query that reads the daily star change on a database with unmeasured (NULL) days: a sentence
    naming the days that were measured. "" for any other query, and for older exports (describe() has their note).

    describe() asks the planner not to sum across unmeasured days, but that is guidance: nothing checks the
    window a query uses, and SUM skips NULLs, so a window with a gap returns the total of its measured days
    only. workflow.run adds this sentence to the definition of every such result, whatever the planner wrote,
    so the answer step and the reader (the definition is shown with the answer) are told what the number covers."""
    if not sql or not _DAILY_STARS.search(sql) or not unmeasured_days_are_null(con):
        return ""
    runs = measured_star_days(con)
    if not runs:
        return "Daily star counts (stars_new) were not measured on any day in this database."
    return (f"Daily star counts (stars_new) were measured only on {_spans(runs)}; every other day is not measured "
            f"(NULL, not 0), so a total over a longer window counts the measured days only.")


AREA_RULES = (
    "A repo can be tracked in several areas: repo_trends has one row per repo and area. A question that names an "
    "area (by its name, its id or the words of its description) means repo_trends.area = that one id: do not add "
    "areas with similar words unless the question asks for them. Repos tracked in an area, as the website counts "
    "them = count(DISTINCT repo_name) FROM repo_trends WHERE area = '<id>' AND status IN ('hot', 'seed', "
    "'retained'). repos.domain is only the first area a repo was filed under: never use it to count or filter an "
    "area. Repos outside these areas are not in the database.")


def area_notes(con: duckdb.DuckDBPyConnection, has_trends: bool) -> str:
    """The areas the data holds (repo_trends.area, repos.domain), each with the name the website shows and its
    description (config/areas.yaml, areas.py), and how area membership is counted. An id the file does not
    name (e.g. in a test database) is listed bare."""
    ids = [r[0] for r in con.execute("SELECT DISTINCT area FROM repo_trends").fetchall()] if has_trends else []
    ids += [r[0] for r in con.execute("SELECT DISTINCT domain FROM repos WHERE domain IS NOT NULL").fetchall()]
    known = areas.by_id()
    order = {a: i for i, a in enumerate(known)}
    ids = sorted(set(ids), key=lambda a: (order.get(a, len(order)), a))
    if not ids:
        return "Areas in the database: (none yet). Repos outside the areas are not in the database."
    lines = []
    for a in ids:
        area = known.get(a)
        lines.append(f"  {a} = {area.name}" + (f": {area.detail}" if area.detail else "") if area else f"  {a}")
    return ("Areas in the database (repo_trends.area holds the id; the website shows the name):\n" +
            "\n".join(lines) + "\n" + AREA_RULES)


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
    missing = list(dict.fromkeys(missing))      # a column NULL on every row is found by both checks above
    if missing:
        parts.append("Not collected in this database (no rows, or NULL or 0 on every row): " + ", ".join(missing) +
                     ". Refuse questions that need them and say they are not collected; never report them as 0.")
    if "repo_daily_metrics.stars_new" in missing and "repo_trends" in present:
        parts.append("Daily star counts are not collected, but stars gained recently are: for stars gained in the past "
                     "30 days (or 'recently', 'this month', 'trending') use repo_trends.stars_30d and say it covers the 30 "
                     "days to its measured_at; for a shorter window (e.g. last week) say daily star counts are not available.")
    start, star_start = data_window(con)[0], star_history_start(con)
    runs = measured_star_days(con) if "repo_daily_metrics.stars_new" not in missing and unmeasured_days_are_null(con) else []
    if runs:
        # newer exports: NULL = not measured, and the measured days can have gaps between them
        spans = _spans(runs)
        both = "repo_daily_metrics.forks_new" not in missing
        parts.append(f"repo_daily_metrics.stars_new{' and forks_new are' if both else ' is'} measured only on {spans}; "
                     f"on every other day {'they are' if both else 'it is'} NULL: not measured, not zero (Known data "
                     f"breaks below say why). Never COALESCE or IFNULL {'them' if both else 'it'} to 0, and never report "
                     f"a NULL day as 0 or as 'no stars'. Sum stars_new over a window "
                     f"only when every day of it is measured (count(stars_new) equals the number of days); otherwise "
                     f"use repo_trends.stars_30d for recent growth (the 30 days to its measured_at), or answer "
                     f"partially: give the measured days and say the others were not measured.")
    # older exports: stars_new reads 0 (not NULL) before star snapshots began, so a sum over them looks like "no stars"
    elif start and star_start and star_start > start + timedelta(days=STAR_GAP_DAYS) and \
            "repo_daily_metrics.stars_new" not in missing:
        parts.append(f"repo_daily_metrics.stars_new is only measured from {star_start} (daily star snapshots began "
                     f"then); on every earlier day it reads 0 because nothing was measured, not because nobody starred. "
                     f"For stars gained in a window that starts before {star_start}, use repo_trends.stars_30d (the 30 "
                     f"days to its measured_at) or answer partially and say daily star counts start {star_start}; never "
                     f"sum stars_new over earlier days or report them as 0.")
    parts.append(area_notes(con, "repo_trends" in present))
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
