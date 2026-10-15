"""GitHub REST API collector: repo state snapshots + incremental event polling."""
from __future__ import annotations

import os
from datetime import datetime, timezone

import duckdb
import requests

API = "https://api.github.com"
EVENTS_PER_PAGE = 100
MAX_EVENT_PAGES = 3  # the events API only returns the latest 300 events


class GitHub:
    def __init__(self, token: str | None = None, session: requests.Session | None = None):
        self.s = session or requests.Session()
        self.s.headers.update({
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        })
        token = token if token is not None else os.environ.get("GITHUB_TOKEN")
        if token:
            self.s.headers["Authorization"] = f"Bearer {token}"
        self.calls = 0
        self.rate_limit_left: int | None = None
        self.has_next = False  # last response had a Link rel="next"

    def get(self, path: str, **params):
        r = self.s.get(f"{API}{path}", params=params, timeout=30)
        self.calls += 1
        left = r.headers.get("X-RateLimit-Remaining")
        if left is not None:
            self.rate_limit_left = int(left)
        r.raise_for_status()
        self.has_next = "next" in r.links
        return r.json()


def _ts(s: str | None) -> datetime | None:
    return datetime.fromisoformat(s.replace("Z", "+00:00")).replace(tzinfo=None) if s else None


def collect_repo(con: duckdb.DuckDBPyConnection, gh: GitHub, full_name: str, domain: str,
                 run_id: str, tier: str = "manual") -> dict:
    """Fetch one repo's state and new events; write snapshot, events and an ingestion_log row."""
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    calls_before = gh.calls
    log = {"run_id": run_id, "fetched_at": now, "tier": tier, "error": None,
           "repo_id": None, "stars_before": None, "stars_after": None,
           "new_events": 0, "gap_detected": False, "hours_since_last": None}
    try:
        repo = gh.get(f"/repos/{full_name}")
        repo_id = repo["id"]
        log["repo_id"] = repo_id

        prev = con.execute(
            "SELECT stars_total, fetched_at FROM repo_snapshots WHERE repo_id = ? "
            "ORDER BY fetched_at DESC LIMIT 1", [repo_id]).fetchone()
        if prev:
            log["stars_before"] = prev[0]
            log["hours_since_last"] = (now - prev[1]).total_seconds() / 3600

        con.execute(
            "INSERT INTO repo_meta VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (repo_id) DO UPDATE "
            "SET repo_name = excluded.repo_name, domain = excluded.domain, language = excluded.language",
            [repo_id, repo["full_name"], domain, repo.get("language"),
             (_ts(repo.get("created_at")) or now).date(), now])
        con.execute(
            "INSERT INTO repo_aliases VALUES (lower(?), ?) ON CONFLICT (name) DO UPDATE "
            "SET repo_id = excluded.repo_id", [full_name, repo_id])
        con.execute(
            "INSERT INTO repo_snapshots VALUES (?, ?, ?, ?, ?, ?, ?)",
            [repo_id, now, repo["stargazers_count"], repo["forks_count"],
             repo["open_issues_count"], repo["archived"], _ts(repo.get("pushed_at"))])
        log["stars_after"] = repo["stargazers_count"]

        new, gap = _collect_events(con, gh, repo["full_name"], repo_id)
        log["new_events"], log["gap_detected"] = new, gap
    except requests.HTTPError as e:
        log["error"] = f"HTTP {e.response.status_code}"
    except Exception as e:  # keep the run going; the error is logged
        log["error"] = repr(e)[:500]

    log["api_calls"] = gh.calls - calls_before
    log["rate_limit_left"] = gh.rate_limit_left
    log["changed"] = (log["new_events"] > 0) or (
        log["stars_before"] is not None and log["stars_after"] is not None
        and log["stars_before"] != log["stars_after"])
    if log["repo_id"] is not None:
        _write_log(con, log)
    return log


def _collect_events(con, gh: GitHub, full_name: str, repo_id: int) -> tuple[int, bool]:
    """Page through recent events until we hit one we already have.

    gap_detected = we read every page we're allowed to and never reached a known
    event, i.e. more happened since the last poll than the API can show us.
    """
    had_events = con.execute(
        "SELECT count(*) > 0 FROM repo_events WHERE repo_id = ?", [repo_id]).fetchone()[0]
    new_total = 0
    for page in range(1, MAX_EVENT_PAGES + 1):
        events = gh.get(f"/repos/{full_name}/events", per_page=EVENTS_PER_PAGE, page=page)
        if not events:
            return new_total, False
        ids = [e["id"] for e in events]
        known = {r[0] for r in con.execute(
            "SELECT event_id FROM repo_events WHERE event_id IN (SELECT unnest(?))", [ids]).fetchall()}
        for e in events:
            if e["id"] in known:
                continue
            payload = e.get("payload") or {}
            pr = payload.get("pull_request") or {}
            con.execute(
                "INSERT INTO repo_events VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
                [e["id"], repo_id, e["type"], payload.get("action"), pr.get("merged"),
                 _ts(e["created_at"])])
            new_total += 1
        if known:
            return new_total, False
        # pages often come back short (GitHub filters events after paginating), so only
        # the Link header tells us whether this was the last page
        if page < MAX_EVENT_PAGES and not gh.has_next:
            return new_total, False
    return new_total, had_events  # read every allowed page without reaching known events


def _write_log(con, log: dict) -> None:
    cols = ["run_id", "repo_id", "fetched_at", "hours_since_last", "tier", "api_calls",
            "stars_before", "stars_after", "new_events", "gap_detected", "changed",
            "rate_limit_left", "error"]
    con.execute(f"INSERT INTO ingestion_log ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                [log[c] for c in cols])
