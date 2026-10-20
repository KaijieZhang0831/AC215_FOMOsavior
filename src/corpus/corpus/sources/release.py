"""Release notes via GET /repos/{owner}/{name}/releases.

Trigger: GraphQL shows a new latest tag, or the repo's own cadence says it is time
(interval = 0.25 / releases-per-day over the last year, clamped to 6 h .. 30 d).
Fetch: page 1 with ETag (304 = nothing new). Every release on the page is upserted, so an
edited note becomes a new version (the same 30-day edit window Renovate re-checks).
First run: follows up to BACKFILL_PAGES pages so history is not empty.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from ..client import GITHUB, Client, parse_ts
from ..scheduler import get_cursor, release_interval_hours, save_cursor
from ..store import Counts, make_doc, upsert_doc
from .repo import RepoState

PER_PAGE = 50
BACKFILL_PAGES = 2


def releases_due(con, repo: RepoState, now: datetime) -> bool:
    cur, next_due, _ = get_cursor(con, "gh_release", repo.repo_name.lower())
    if not cur:
        return True
    if repo.latest_release_tag and cur.get("latest_tag") != repo.latest_release_tag:
        return True
    return next_due is None or next_due <= now


def collect_releases(con, client: Client, repo: RepoState, now: datetime) -> Counts:
    scope = repo.repo_name.lower()
    cur, _, _ = get_cursor(con, "gh_release", scope)
    counts = Counts()
    first_run = not cur
    etag, n_365, seen = None, cur.get("n_365d", 0), 0
    year_ago = now - timedelta(days=365)
    for page in range(1, (BACKFILL_PAGES if first_run else 1) + 1):
        r = client.get(f"{GITHUB}/repos/{repo.repo_name}/releases", {"per_page": PER_PAGE, "page": page},
                       etag=cur.get("etag") if page == 1 else None)
        if r.status == 304:
            hours = release_interval_hours(n_365)
            save_cursor(con, "gh_release", scope, {**cur, "latest_tag": repo.latest_release_tag}, "unchanged", hours, now)
            return counts
        if r.status == 404 or not r.body:
            break
        if page == 1:
            etag, n_365 = r.etag, 0
        for rel in r.body:
            if rel.get("draft"):
                continue
            published = parse_ts(rel.get("published_at"))
            if published and published >= year_ago:
                n_365 += 1
            seen += 1
            tag = rel.get("tag_name") or ""
            title = f"{repo.repo_name} {rel.get('name') or tag}".strip()
            d = make_doc(f"gh_release:{repo.repo_id}:{tag}", "release_note", "github", rel.get("html_url"),
                         repo.ref, title, f"# {title}\n\n{rel.get('body') or ''}", published, r.fetch_id,
                         meta={"tag_name": tag, "is_prerelease": bool(rel.get("prerelease")),
                               "author": (rel.get("author") or {}).get("login")})
            if d:
                counts.add(upsert_doc(con, d, now))
        if not r.has_next:
            break
    hours = release_interval_hours(n_365)
    save_cursor(con, "gh_release", scope, {"etag": etag, "latest_tag": repo.latest_release_tag, "n_365d": n_365},
                "ok", hours, now)
    return counts
