"""Daily ranking: which projects are hot in each area right now.

For every area (config/areas.yaml):
  1. search GitHub for repos carrying each of the area's topics - twice: the most-starred overall and
     the most-starred created in the last 180 days (so new projects are not drowned by incumbents);
  2. drop forks, archived repos, courses / book lists / awesome-lists;
  3. measure stars gained in the last 30 days (/stargazers/history, cached for a day) and flag bursts;
  4. the top N by 30-day stars are "hot"; seeds are always in; anything hot in the last 365 days is
     "retained" so the corpus keeps following it and "what was hot in spring" stays answerable.
Ranking by windowed stars rather than total stars is what every trending system does (RESEARCH.md).
"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime, timedelta

from .client import GITHUB, Client
from .config import Area

SEARCH = f"{GITHUB}/search/repositories"
SEARCH_PAUSE = 2.1          # search API: 30 requests/min authenticated
MIN_STARS = 100
PUSHED_WITHIN_DAYS = 90
NEW_WITHIN_DAYS = 180
PER_PAGE = 50
POOL_PER_AREA = 100         # candidates whose velocity we measure per area per day (= GitHub points)
TOP_N = 30
RETAIN_DAYS = 365
VELOCITY_TTL_H = 20
EXCLUDE_TOPICS = {"awesome", "awesome-list", "tutorial", "tutorials", "course", "courses", "learning-resources", "interview",
                  "interview-questions", "cheatsheet", "cheatsheets", "roadmap", "books", "examples", "demo", "boilerplate",
                  "template", "templates", "starter-kit", "paper-list", "papers", "survey"}
# The hot list is shown as is (hot.json, the dashboard): a repo whose name or description matches the agent's content
# filter (sexual content, uncensored models, jailbreaks, ...) is never ranked. A copy of SENSITIVE in
# src/agent/agent/content_filter.py; tests/test_corpus.py fails when the two differ.
SENSITIVE = re.compile(
    r"nsfw|uncensor|jailbr(?:ea|o)k|abliterat|porn|hentai|\bnudes?\b|\bnudity\b|\bnaked\b|sexually\s+explicit|"
    r"\berotic|"
    r"\bno\s+content\s+filters?\b|\b(?:no|without|disabl\w+)\s+censorship\b|\bno\s+prompt\s+rejections\b|"
    r"\bfuck\w*|\basshole",
    re.IGNORECASE)
EXCLUDE_WORDS = ("awesome", "tutorial", "cheatsheet", "cheat-sheet", "roadmap", "interview", "-examples", "paper-list", "-papers",
                 "papers", "paper", "course", "courses", "curriculum", "handbook", "textbook", "book", "books", "lecture",
                 "edition", "from-scratch", "from scratch", "days-of", "days of", "for-beginners", "for beginners", "learn-",
                 "learning-path", "collection of", "curated list", "list of", "resources", "notes", "exercises", "bootcamp",
                 "cookbook", "playbook", "guide to")   # "skills" and "prompts" are genres people follow now, so they stay
MIN_TOPIC_MATCH = 2         # a repo must carry >= 2 of the area's topics, or name one of them in its description
BURST_SHARE = 0.8           # >= 80 % of all stars arrived in the last 30 days (and >= 1000 stars): flag it


def rank_areas(con, client: Client, areas: list[Area], now: datetime, top_n: int = TOP_N,
               pool: int = POOL_PER_AREA, log=print) -> dict[str, int]:
    """Refresh area_member for every area. Returns {area: number of hot repos}."""
    filed: set[str] = set()           # a repo that qualifies for two areas is filed under the first
    summary = {}
    for area in areas:
        cands = _search_candidates(client, area, now)
        shortlist = sorted(cands.values(), key=lambda c: -(c["stars"] or 0))[:pool]
        for c in shortlist:
            c.update(velocity(con, client, c["repo"], c["stars"], now))
        shortlist.sort(key=lambda c: -(c["stars_30d"] or 0))
        hot = [c for c in shortlist if c["repo"].lower() not in filed][:top_n]
        for c in area.seeds:
            if c.lower() not in {h["repo"].lower() for h in hot}:
                v = velocity(con, client, c, None, now)
                hot.append({"repo": c, "stars": v.get("stars"), **_known_repo(con, c), **v, "seed": True})
        _write_members(con, area, hot, now)
        filed |= {h["repo"].lower() for h in hot}
        summary[area.name] = len(hot)
        log(f"  {area.name:<22} {len(cands):>4} candidates -> {len(hot)} hot; top: "
            + ", ".join(f"{h['repo']} (+{h['stars_30d']})" for h in hot[:3]))
    return summary


def _known_repo(con, full_name: str) -> dict:
    """Language and description of a seed from its last ingest state (gh_repo cursor): seeds that never show up
    in the search results would otherwise reach the hot list and repo_trends with both NULL."""
    row = con.execute("SELECT cursor FROM source_cursor WHERE source = 'gh_repo' AND scope_id = ?",
                      [full_name.lower()]).fetchone()
    cur = (json.loads(row[0]) if isinstance(row[0], str) else row[0]) if row else None
    st = (cur or {}).get("state") or {}
    return {"language": st.get("language"), "description": (st.get("description") or "")[:200] or None}


def _search_candidates(client: Client, area: Area, now: datetime) -> dict[str, dict]:
    """Three searches per topic: most-starred repos carrying the topic, most-starred recently created ones, and
    most-starred repos naming the topic's words in their name or description. The third one catches big projects
    that never set any GitHub topic (Genesis, lerobot, trl ...), which the first two cannot see."""
    pushed = (now - timedelta(days=PUSHED_WITHIN_DAYS)).date().isoformat()
    created = (now - timedelta(days=NEW_WITHIN_DAYS)).date().isoformat()
    cands: dict[str, dict] = {}
    area_topics = {t.lower() for t in area.topics}
    words = {t.lower().replace("-", " ") for t in area.topics} | {k.lower() for k in area.keywords}
    filters = f"stars:>={MIN_STARS} pushed:>={pushed} archived:false fork:false"
    queries = []
    for topic in area.topics:
        queries += [f"topic:{topic} {filters}", f"topic:{topic} {filters} created:>={created}"]
    for phrase in sorted(words):
        queries.append(f'"{phrase}" in:name,description {filters}')
    for q in queries:
        r = client.get(SEARCH, {"q": q, "sort": "stars", "order": "desc", "per_page": PER_PAGE})
        time.sleep(SEARCH_PAUSE)
        for item in (r.body or {}).get("items", []) if r.status == 200 else []:
            full = item["full_name"]
            its = {t.lower() for t in item.get("topics") or []}
            desc = (item.get("description") or "")
            blob = f"{full} {desc}".lower()
            if its & EXCLUDE_TOPICS or any(w in blob for w in EXCLUDE_WORDS) or SENSITIVE.search(f"{full} {desc}"):
                continue
            matched = its & area_topics
            desc_words = desc.lower().replace("-", " ")
            if len(matched) < min(MIN_TOPIC_MATCH, len(area_topics)) and not any(w in desc_words for w in words):
                continue  # one incidental topic tag is not membership
            cands.setdefault(full, {"repo": full, "stars": item.get("stargazers_count"), "language": item.get("language"),
                                    "description": desc[:200], "matched_topics": sorted(matched)})
    return cands


def velocity(con, client: Client, full_name: str, stars: int | None, now: datetime) -> dict:
    """Stars gained in the last 30 days (+ burst flag), cached in repo_velocity for VELOCITY_TTL_H."""
    row = con.execute("SELECT measured_at, stars, stars_30d, burst FROM repo_velocity WHERE repo_name = ?", [full_name]).fetchone()
    if row and (now - row[0]) < timedelta(hours=VELOCITY_TTL_H):
        total = stars if stars is not None else row[1]
        giant = bool(row[2] and row[2] >= 1000 and total and row[2] / total >= BURST_SHARE)   # recompute from the cached numbers
        return {"stars": total, "stars_30d": row[2], "burst": bool(row[3]) or giant}
    r = client.get(f"{GITHUB}/repos/{full_name}/stargazers/history")
    stars_30d, burst = None, None
    if r.status == 200 and isinstance(r.body, list):
        since = int((now - timedelta(days=30)).timestamp())
        days = [n for week in r.body for i, n in enumerate(week.get("days") or []) if week["week"] + i * 86400 >= since]
        stars_30d = sum(days)
        one_day_spike = stars_30d >= 50 and bool(days) and max(days) / stars_30d > 0.5
        month_old_giant = stars_30d >= 1000 and stars is not None and stars > 0 and stars_30d / stars >= BURST_SHARE
        burst = bool(one_day_spike or month_old_giant)
    con.execute("INSERT INTO repo_velocity VALUES (?, ?, ?, ?, ?) ON CONFLICT (repo_name) DO UPDATE SET "
                "measured_at = excluded.measured_at, stars = excluded.stars, stars_30d = excluded.stars_30d, burst = excluded.burst",
                [full_name, now, stars, stars_30d, burst])
    return {"stars": stars, "stars_30d": stars_30d, "burst": burst}


def _write_members(con, area: Area, hot: list[dict], now: datetime) -> None:
    # everything previously hot/seed becomes retained; today's list overwrites
    con.execute("UPDATE area_member SET status = 'retained', rank = NULL, updated_at = ? WHERE area = ? AND status IN ('hot', 'seed')",
                [now, area.name])
    for i, c in enumerate(hot, 1):
        status = "seed" if c.get("seed") else "hot"
        con.execute(
            "INSERT INTO area_member VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (area, repo_name) DO UPDATE SET "
            "status = excluded.status, rank = excluded.rank, stars = excluded.stars, stars_30d = excluded.stars_30d, "
            "burst = excluded.burst, language = coalesce(excluded.language, language), "
            "description = coalesce(excluded.description, description), last_hot_at = excluded.last_hot_at, updated_at = excluded.updated_at",
            [area.name, c["repo"], status, None if status == "seed" else i, c.get("stars"), c.get("stars_30d"), c.get("burst"),
             c.get("language"), c.get("description"), now, now, now])
    con.execute("DELETE FROM area_member WHERE area = ? AND status = 'retained' AND last_hot_at < ?",
                [area.name, now - timedelta(days=RETAIN_DAYS)])


def members(con, areas: list[Area]) -> list[tuple[str, str]]:
    """(repo_name, area) for every tracked project, hot and retained, in area order; one area per repo."""
    order = {a.name: i for i, a in enumerate(areas)}
    rows = con.execute("SELECT repo_name, area FROM area_member").fetchall()
    best: dict[str, str] = {}
    for repo, area in rows:
        if area in order and (repo not in best or order[area] < order[best[repo]]):
            best[repo] = area
    return sorted(best.items(), key=lambda kv: (order[kv[1]], kv[0].lower()))
