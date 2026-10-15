"""Refresh scheduler v1: hand-written rules.

Decides which repos to refresh this run under an API-call budget. Every fetch is
written to ingestion_log, which becomes the training data for the MS3 learned
scheduler (predict "will this repo have changed?" from the features below and
replace TIER_HOURS with the model's ranking).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

import duckdb

from .config import Domain

# How long to wait between refreshes, per tier.
TIER_HOURS = {"new": 0, "hot": 1, "warm": 6, "cold": 24, "archived": 168}
EST_CALLS_PER_REPO = 2  # repo + first events page


@dataclass
class Job:
    full_name: str
    domain: str
    tier: str
    priority: float


def _tier(last: dict | None, archived: bool | None) -> str:
    if last is None:
        return "new"
    if archived:
        return "archived"
    if last["gap_detected"] or (last["new_events"] or 0) >= 50:
        return "hot"
    if last["changed"]:
        return "warm"
    return "cold"


def plan(con: duckdb.DuckDBPyConnection, domains: list[Domain], budget: int,
         now: datetime | None = None) -> list[Job]:
    now = now or datetime.now(timezone.utc).replace(tzinfo=None)
    rows = con.execute("""
        SELECT a.name, l.fetched_at, l.new_events, l.gap_detected, l.changed, r.archived
        FROM (SELECT name, repo_id FROM repo_aliases
              UNION SELECT lower(repo_name), repo_id FROM repo_meta) a
        JOIN (SELECT * FROM ingestion_log WHERE error IS NULL
              QUALIFY row_number() OVER (PARTITION BY repo_id ORDER BY fetched_at DESC) = 1) l
          USING (repo_id)
        LEFT JOIN repos r USING (repo_id)
    """).fetchall()
    last = {r[0]: {"fetched_at": r[1], "new_events": r[2], "gap_detected": r[3],
                   "changed": r[4], "archived": r[5]} for r in rows}

    jobs = []
    for d in domains:
        for name in d.repos:
            info = last.get(name.lower())
            tier = _tier(info, info["archived"] if info else None)
            if info is None:
                priority = float("inf")
            else:
                hours = (now - info["fetched_at"]).total_seconds() / 3600
                priority = hours / TIER_HOURS[tier]
                if priority < 1:
                    continue  # not due yet
            jobs.append(Job(name, d.name, tier, priority))

    jobs.sort(key=lambda j: j.priority, reverse=True)
    return jobs[: max(budget // EST_CALLS_PER_REPO, 0)]
