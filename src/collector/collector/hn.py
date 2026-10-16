"""Hacker News stories that link to a tracked repo (via the Algolia HN Search API).

Limitation: only stories whose URL points at the GitHub repo are matched; stories
linking to a project's own website are missed.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import duckdb
import requests

ALGOLIA = "https://hn.algolia.com/api/v1/search"


def collect_hn(con: duckdb.DuckDBPyConnection, repo_id: int, full_name: str,
               days: int = 365, session: requests.Session | None = None) -> int:
    s = session or requests.Session()
    now = datetime.now(timezone.utc)
    since = int((now - timedelta(days=days)).timestamp())
    needle = f"github.com/{full_name}".lower()
    r = s.get(ALGOLIA, params={
        "query": f"github.com/{full_name}",
        "tags": "story",
        "restrictSearchableAttributes": "url",
        "numericFilters": f"created_at_i>{since}",
        "hitsPerPage": 100,
    }, timeout=30)
    r.raise_for_status()
    n = 0
    for h in r.json().get("hits", []):
        url = (h.get("url") or "").lower()
        # exact repo match: avoid owner/repo-extras matching owner/repo
        if needle not in url or url.split(needle, 1)[1][:1] not in ("", "/", "#", "?"):
            continue
        con.execute(
            "INSERT INTO hn_stories VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (story_id) DO UPDATE "
            "SET score = excluded.score, num_comments = excluded.num_comments, fetched_at = excluded.fetched_at",
            [int(h["objectID"]), repo_id, h.get("title"), h.get("url"), h.get("points"),
             h.get("num_comments"), datetime.fromtimestamp(h["created_at_i"], timezone.utc).replace(tzinfo=None),
             now.replace(tzinfo=None)])
        n += 1
    return n
