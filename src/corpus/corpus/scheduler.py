"""Refresh rules v2, grounded in the crawler-freshness literature (see RESEARCH.md).

- Where the change history is complete (release dates) compute the change rate, do not guess:
  interval = 0.25 / rate, i.e. check about four times as often as the thing changes
  (time-averaged freshness ~0.88, Cho & Garcia-Molina 2003), clamped to [min, max].
- Where a cheap change signal exists (default-branch commit for the README, Firebase comment
  count for an HN thread) check only when the signal moved, plus a safety pass.
- HN threads are scheduled by age, not by rate: 93% of comments arrive within 24 h and
  100% within a week in our own data.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta

import duckdb

DAY = 24.0

# releases: interval from the repo's own cadence, clamped
RELEASE_MIN_H, RELEASE_MAX_H = 6.0, 30 * DAY
RELEASE_PRIOR_DAYS = 30.0          # prior cadence for repos with little history (MSR 2023: median ~30 d)
# README: fetch when the default branch moved; otherwise a weekly safety pass
README_SAFETY_H = 7 * DAY
# HN discovery search per repo, by activity tier
HN_SEARCH_H = {"hot": DAY, "warm": DAY, "cold": 3 * DAY, "archived": 7 * DAY}
# HN thread re-fetch by age
HN_FRESH_DAYS, HN_SETTLING_DAYS = 2, 7


def tier(pushed_at: datetime | None, archived: bool | None, now: datetime) -> str:
    if archived:
        return "archived"
    if pushed_at is None:
        return "cold"
    age_days = (now - pushed_at).total_seconds() / 86400
    return "hot" if age_days <= 7 else "warm" if age_days <= 30 else "cold"


def release_interval_hours(n_releases_365d: int) -> float:
    """0.25 / rate, with a weak prior so a repo with one release is not checked every 6 h forever."""
    rate_per_day = (n_releases_365d + 1) / (365.0 + RELEASE_PRIOR_DAYS)
    return min(RELEASE_MAX_H, max(RELEASE_MIN_H, 0.25 / rate_per_day * DAY))


def hn_thread_due(event_time: datetime | None, last_fetch: datetime | None, now: datetime) -> bool:
    """Every run for 2 days, daily until a week, then frozen."""
    if event_time is None:
        return False
    age_days = (now - event_time).total_seconds() / 86400
    if age_days <= HN_FRESH_DAYS:
        return True
    if age_days <= HN_SETTLING_DAYS:
        return last_fetch is None or (now - last_fetch) >= timedelta(hours=DAY)
    return False


def get_cursor(con: duckdb.DuckDBPyConnection, source: str, scope: str) -> tuple[dict, datetime | None, datetime | None]:
    """Returns (cursor dict, next_due_at, last_run_at)."""
    row = con.execute("SELECT cursor, next_due_at, last_run_at FROM source_cursor WHERE source = ? AND scope_id = ?",
                      [source, scope]).fetchone()
    if not row:
        return {}, None, None
    return (json.loads(row[0]) if row[0] else {}), row[1], row[2]


def is_due(con, source: str, scope: str, now: datetime) -> bool:
    _, next_due, _ = get_cursor(con, source, scope)
    return next_due is None or next_due <= now


def save_cursor(con, source: str, scope: str, cursor: dict, status: str, hours: float, now: datetime) -> None:
    con.execute(
        "INSERT INTO source_cursor VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (source, scope_id) DO UPDATE SET "
        "cursor = excluded.cursor, interval_hours = excluded.interval_hours, last_run_at = excluded.last_run_at, "
        "next_due_at = excluded.next_due_at, last_status = excluded.last_status",
        [source, scope, json.dumps(cursor, default=str), hours, now, now + timedelta(hours=hours), status])
