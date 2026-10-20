"""README via GET /repos/{owner}/{name}/readme (JSON with base64 content).

Trigger: the default branch moved since the last check (any push), or the weekly safety
pass is due. The request is conditional, so a push that did not touch the README costs
nothing (304). event_time = the repo's last push, the closest timestamp the API gives.
"""
from __future__ import annotations

import base64
from datetime import datetime

from ..client import GITHUB, Client
from ..scheduler import README_SAFETY_H, get_cursor, save_cursor
from ..store import Counts, make_doc, upsert_doc
from .repo import RepoState


def readme_due(con, repo: RepoState, now: datetime) -> bool:
    cur, next_due, _ = get_cursor(con, "gh_readme", repo.repo_name.lower())
    if not cur:
        return True
    if repo.head_oid and cur.get("head_oid") != repo.head_oid:
        return True
    return next_due is None or next_due <= now


def collect_readme(con, client: Client, repo: RepoState, now: datetime) -> Counts:
    scope = repo.repo_name.lower()
    cur, _, _ = get_cursor(con, "gh_readme", scope)
    counts = Counts()
    r = client.get(f"{GITHUB}/repos/{repo.repo_name}/readme", etag=cur.get("etag"))
    if r.status == 304:
        counts.add("unchanged")
        save_cursor(con, "gh_readme", scope, {**cur, "head_oid": repo.head_oid}, "unchanged", README_SAFETY_H, now)
        return counts
    if r.status == 404:
        save_cursor(con, "gh_readme", scope, {**cur, "head_oid": repo.head_oid}, "gone", README_SAFETY_H, now)
        return counts
    b = r.body
    text = base64.b64decode(b.get("content") or "").decode("utf-8", "replace")
    d = make_doc(f"gh_readme:{repo.repo_id}", "readme", "github", b.get("html_url"), repo.ref,
                 f"{repo.repo_name} README", text, repo.pushed_at, r.fetch_id,
                 meta={"path": b.get("path"), "sha": b.get("sha"), "description": repo.description,
                       "homepage": repo.homepage, "topics": repo.topics, "language": repo.language,
                       "license": repo.license, "stars_at_fetch": repo.stars})
    if d:
        counts.add(upsert_doc(con, d, now))
    save_cursor(con, "gh_readme", scope, {"etag": r.etag, "sha": b.get("sha"), "head_oid": repo.head_oid},
                "ok", README_SAFETY_H, now)
    return counts
