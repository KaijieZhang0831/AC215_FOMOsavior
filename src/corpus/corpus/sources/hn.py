"""Hacker News threads about a repo.

Discovery (Algolia search, cursor = newest created_at_i seen):
  1. stories whose URL points at github.com/owner/repo (precise, misses blog-post submissions);
  2. stories whose title names the project, kept only when the link goes to the repo's own
     site or GitHub org (catches "Show HN: Foo 2.0" posts that link to a blog or docs page).
Re-fetch (threads grow for about a week: 93% of comments in 24 h, 100% in 7 d in our data):
  every run for 2 days, daily until 7 days, then frozen. Before pulling the whole tree from
  Algolia, ask the official Firebase API (no rate limit) whether score or comment count moved.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

from ..client import Client
from ..clean import clean_md
from ..scheduler import HN_SEARCH_H, get_cursor, hn_thread_due, save_cursor
from ..store import Counts, make_doc, upsert_doc
from .repo import RepoState

SEARCH = "https://hn.algolia.com/api/v1/search"
ITEM = "https://hn.algolia.com/api/v1/items/{id}"
FIREBASE_ITEM = "https://hacker-news.firebaseio.com/v0/item/{id}.json"
BACKFILL_DAYS = 365
MIN_POINTS_URL = 5          # story links straight to the repo
MIN_POINTS_TITLE = 20       # story only names the project: higher bar
MIN_NAME_LEN = 5
MAX_COMMENTS = 8
# project names that are also ordinary words or shared by unrelated things; never searched by title
AMBIGUOUS = {"arrow", "newton", "dynamo", "neon", "turso", "harmony", "genesis", "iris", "sail", "hatch",
             "ibis", "daft", "gymnasium", "diesel", "poetry", "matchit", "fuzztest", "mamba", "conda", "velox",
             "stan", "falco", "tracee", "brainstorm3", "emcee", "specutils"}


def collect_hn(con, client: Client, repo: RepoState, now: datetime) -> Counts:
    scope = repo.repo_name.lower()
    cur, _, _ = get_cursor(con, "hn", scope)
    hours = HN_SEARCH_H[repo.tier]
    counts = Counts()
    since = cur.get("since") or int((now - timedelta(days=BACKFILL_DAYS)).replace(tzinfo=timezone.utc).timestamp())
    owner, name = repo.repo_name.split("/", 1)
    needle = f"github.com/{repo.repo_name}".lower()
    allowed_hosts = _allowed_hosts(repo)

    def search(params):
        r = client.get(SEARCH, {"tags": "story", "numericFilters": f"created_at_i>{since}", "hitsPerPage": 100, **params},
                       source="hn")
        return (r.body or {}).get("hits", []) if r.status == 200 else []

    ids, newest = {}, since
    hits = search({"query": f"github.com/{repo.repo_name}", "restrictSearchableAttributes": "url"})
    newest = max([newest] + [int(h.get("created_at_i") or 0) for h in hits])  # cursor moves past every hit seen
    for h in hits:
        url = (h.get("url") or "").lower()
        if needle not in url or url.split(needle, 1)[1][:1] not in ("", "/", "#", "?"):
            continue  # owner/repo-extras must not match owner/repo
        if (h.get("points") or 0) >= MIN_POINTS_URL:
            ids[int(h["objectID"])] = "url"
    if len(name) >= MIN_NAME_LEN and name.lower() not in AMBIGUOUS:
        word = re.compile(r"(?<![\w-])" + re.escape(name) + r"(?![\w-])", re.I)
        hits = search({"query": name, "restrictSearchableAttributes": "title"})
        newest = max([newest] + [int(h.get("created_at_i") or 0) for h in hits])
        for h in hits:
            host = (urlparse(h.get("url") or "").hostname or "").lower()
            path = (urlparse(h.get("url") or "").path or "").lower()
            on_repo_site = host in allowed_hosts or (host == "github.com" and path.startswith(f"/{owner.lower()}/"))
            if not word.search(h.get("title") or "") or not on_repo_site or (h.get("points") or 0) < MIN_POINTS_TITLE:
                continue
            ids.setdefault(int(h["objectID"]), "title")

    # recent stories we already hold: re-fetch while the thread is still growing
    held = con.execute(
        "SELECT CAST(split_part(doc_id, ':', 2) AS BIGINT), event_time, valid_from, meta FROM doc "
        "WHERE valid_to IS NULL AND doc_type = 'hn_story' AND repo_id = ? AND event_time > ?",
        [repo.repo_id, now - timedelta(days=7)]).fetchall()
    for sid, event_time, last_fetch, meta in held:
        if sid in ids or not hn_thread_due(event_time, last_fetch, now):
            continue
        m = json.loads(meta) if meta else {}
        fb = client.get(FIREBASE_ITEM.format(id=sid), source="hn")
        if fb.status == 200 and fb.body and fb.body.get("descendants") == m.get("num_comments") \
                and fb.body.get("score") == m.get("points"):
            counts.add("unchanged")
            continue
        ids[sid] = "refresh"

    for sid, how in ids.items():
        it = client.get(ITEM.format(id=sid), source="hn")
        if it.status != 200 or not it.body:
            continue
        d = story_doc(it.body, repo, it.fetch_id, how)
        if d:
            counts.add(upsert_doc(con, d, now))
    save_cursor(con, "hn", scope, {"since": newest}, "ok", hours, now)
    return counts


def _allowed_hosts(repo: RepoState) -> set[str]:
    hosts = set()
    if repo.homepage:
        host = (urlparse(repo.homepage if "://" in repo.homepage else "https://" + repo.homepage).hostname or "").lower()
        if host and host not in {"github.com", "pypi.org", "crates.io", "npmjs.com", "www.npmjs.com"}:
            hosts.add(host)
            hosts.add(host.removeprefix("www."))
            hosts.add("www." + host.removeprefix("www."))
    return hosts


def story_doc(item: dict, repo: RepoState, fetch_id: str | None, matched_by: str = "url"):
    sid = int(item["id"])
    title = item.get("title") or ""
    parts = [f"# {title}", f"Link: {item.get('url') or ''}", ""]
    if item.get("text"):
        parts.append(clean_md(item["text"]))
    comments = sorted([c for c in item.get("children", []) if c.get("text")],
                      key=lambda c: -len(c.get("children", [])))[:MAX_COMMENTS]
    for c in comments:
        parts.append(f"## Comment by {c.get('author')}\n\n{clean_md(c['text'])}")
    n_comments = _count(item)
    return make_doc(f"hn_story:{sid}", "hn_story", "hn", f"https://news.ycombinator.com/item?id={sid}", repo.ref,
                    title, "\n\n".join(parts), _ts(item.get("created_at")), fetch_id,
                    meta={"points": item.get("points"), "num_comments": n_comments, "author": item.get("author"),
                          "link_url": item.get("url"), "n_comments_included": len(comments),
                          "matched_by": "refresh" if matched_by == "refresh" else matched_by})


def _count(node: dict) -> int:
    return sum(1 + _count(c) for c in node.get("children", []))


def _ts(s: str | None) -> datetime | None:
    return datetime.fromisoformat(s.replace("Z", "+00:00")).replace(tzinfo=None) if s else None
