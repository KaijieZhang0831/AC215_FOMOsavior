"""HTTP client shared by every source: auth, ETag conditional requests, GraphQL, raw_fetch log, call budget.

Quota accounting follows GitHub's rules: an authenticated conditional request answered 304
is free; a GraphQL query costs what its rateLimit.cost says. Non-GitHub hosts (HN Algolia,
HN Firebase, deps.dev) never count. When GitHub's hourly limit is exhausted the client sleeps
until the reset instead of failing, so an unattended daemon just slows down. The per-cycle
`budget` is a safety cap on top of that.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import time
from dataclasses import dataclass
from datetime import datetime, timezone

import duckdb
import requests

GITHUB = "https://api.github.com"
GRAPHQL = "https://api.github.com/graphql"
MAX_WAIT_S = 3700
log = logging.getLogger("corpus.client")


class BudgetExhausted(Exception):
    pass


def load_token() -> str | None:
    """GITHUB_TOKEN from the environment (.env), else the file named by GITHUB_TOKEN_FILE (default secrets/github_token).
    Both locations are git-ignored. The token is never logged."""
    tok = os.environ.get("GITHUB_TOKEN", "").strip()
    if tok:
        return tok
    path = os.environ.get("GITHUB_TOKEN_FILE", "secrets/github_token")
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().strip() or None
    except OSError:
        return None


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)


def parse_ts(s: str | None) -> datetime | None:
    return datetime.fromisoformat(s.replace("Z", "+00:00")).replace(tzinfo=None) if s else None


@dataclass
class Resp:
    status: int
    body: object | None          # None on 304 and 404
    etag: str | None
    fetch_id: str | None
    has_next: bool = False
    last_page: int | None = None


class Client:
    def __init__(self, con: duckdb.DuckDBPyConnection, token: str | None = None,
                 session: requests.Session | None = None, budget: int = 400, keep_raw: bool = True):
        self.con = con
        self.s = session or requests.Session()
        self.s.headers.update({
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "fomosavior-corpus",
        })
        token = token if token is not None else load_token()
        self.has_token = bool(token)
        if token:
            self.s.headers["Authorization"] = f"Bearer {token}"
        self.budget = budget
        self.keep_raw = keep_raw
        self.calls = 0          # HTTP requests made
        self.quota_used = 0     # GitHub points that counted against the rate limit
        self.rate_limit_left: int | None = None
        self.rate_limit_reset: int | None = None
        self.waited_s = 0.0

    # ---- rate limit handling ----
    def _check_budget(self):
        if self.quota_used >= self.budget:
            raise BudgetExhausted(f"cycle budget of {self.budget} GitHub points used")

    def _note_limits(self, r):
        left, reset = r.headers.get("X-RateLimit-Remaining"), r.headers.get("X-RateLimit-Reset")
        if left is not None:
            self.rate_limit_left = int(left)
        if reset is not None:
            self.rate_limit_reset = int(reset)

    def _wait_for_reset(self, why: str):
        wait = min(MAX_WAIT_S, max(5, (self.rate_limit_reset or int(time.time()) + 60) - int(time.time()) + 2))
        log.warning("%s; sleeping %d s until the GitHub rate limit resets", why, wait)
        time.sleep(wait)
        self.waited_s += wait

    def _limited(self, r) -> bool:
        return r.status_code in (403, 429) and (self.rate_limit_left == 0 or "retry-after" in {k.lower() for k in r.headers})

    def rate_limit(self) -> dict | None:
        """GET /rate_limit: free, never counts. Returns the 'core' and 'search' buckets."""
        r = self.s.get(f"{GITHUB}/rate_limit", timeout=30)
        self.calls += 1
        if r.status_code != 200:
            return None
        res = r.json().get("resources", {})
        self._note_limits(r)
        return {"core": res.get("core"), "search": res.get("search"), "graphql": res.get("graphql")}

    # ---- requests ----
    def get(self, url: str, params: dict | None = None, etag: str | None = None,
            source: str = "github", accept: str | None = None) -> Resp:
        if source == "github":
            self._check_budget()
        headers = {}
        if etag:
            headers["If-None-Match"] = etag
        if accept:
            headers["Accept"] = accept
        for attempt in range(3):
            r = self.s.get(url, params=params, headers=headers, timeout=30)
            self.calls += 1
            self._note_limits(r)
            if source == "github" and self._limited(r):
                ra = r.headers.get("Retry-After")
                if ra:
                    time.sleep(min(int(ra), 120))
                    self.waited_s += min(int(ra), 120)
                else:
                    self._wait_for_reset(f"GitHub rate limit hit on {url}")
                continue
            if r.status_code >= 500 and attempt < 2:
                time.sleep(2 * (attempt + 1))
                continue
            break
        if r.status_code == 304:
            return Resp(304, None, etag, None)
        if source == "github":
            self.quota_used += 1
        if r.status_code == 404:
            return Resp(404, None, None, None)
        r.raise_for_status()
        body = r.json()
        new_etag = r.headers.get("ETag")
        fetch_id = self._log(source, getattr(r, "url", url), params, r.status_code, new_etag, body) if self.keep_raw else None
        links = getattr(r, "links", None) or {}
        last = None
        if "last" in links:
            try:
                last = int(links["last"]["url"].rsplit("page=", 1)[1].split("&")[0])
            except (ValueError, IndexError):
                last = None
        return Resp(r.status_code, body, new_etag, fetch_id, "next" in links, last)

    def graphql(self, query: str) -> dict:
        """POST one GraphQL document; returns the `data` object. Quota = rateLimit.cost (ask for it in the query)."""
        self._check_budget()
        for attempt in range(4):             # GitHub answers 502/504 when a query is slow; back off and retry
            r = self.s.post(GRAPHQL, json={"query": query}, timeout=60)
            self.calls += 1
            self._note_limits(r)
            if self._limited(r):
                self._wait_for_reset("GitHub GraphQL rate limit hit")
                continue
            if r.status_code < 500 or attempt == 3:
                break
            time.sleep(2 * (attempt + 1))
        r.raise_for_status()
        body = r.json()
        data = body.get("data") or {}
        cost = ((data.get("rateLimit") or {}).get("cost")) or 1
        self.quota_used += int(cost)
        remaining = (data.get("rateLimit") or {}).get("remaining")
        if remaining is not None:
            self.rate_limit_left = int(remaining)
        if self.keep_raw:
            self._log("github", GRAPHQL, {"q": hashlib.sha1(query.encode()).hexdigest()[:12]}, r.status_code, None, body)
        if not data and body.get("errors"):
            raise RuntimeError(f"GraphQL: {body['errors'][0].get('message', '')[:200]}")
        return data

    def _log(self, source, url, params, status, etag, body) -> str:
        now = utcnow()
        fetch_id = hashlib.sha1(f"{url}|{json.dumps(params or {}, sort_keys=True)}|{now.isoformat()}".encode()).hexdigest()[:40]
        self.con.execute("INSERT OR IGNORE INTO raw_fetch VALUES (?, ?, ?, ?, ?, ?, ?)",
                         [fetch_id, source, url, status, etag, now, json.dumps(body)])
        return fetch_id
