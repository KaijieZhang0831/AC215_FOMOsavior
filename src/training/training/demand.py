"""Offline demand report from /ask log lines: what users ask about, how that changes, where the data falls short.

    python -m training.demand report LOG.jsonl [--since 7d] [--min-count 5] [--json]
                                    [--html OUT.html [--db fomo.duckdb] [--hot hot.json]]
    python -m training.demand sample OUT.jsonl [--days 30] [--seed 0] [--areas config/areas.yaml]

LOG.jsonl holds one JSON object per line: the agent's own log line (`request_fields` in agent/api.py) or a
Cloud Logging export, where that object sits under "jsonPayload" and the time under "timestamp". Only lines
with event == "ask" count. The log never holds the question text; demand is read from derived fields
(agent/demand_fields.py): keywords, repos, areas, the Hacker News posts the answer cited, and the behavior.
Keywords are made singular again here, so older logs count the same way.

  report  for developers: counts for the whole log or the last N days (--since 7d), refusals and partial
          answers, the terms rising against the period before, possible data gaps. --html also writes the
          page for users, "Question trends": a keyword or area cloud for the past 24 hours,
          3 or 7 days, a 30-day timeline (hover a point to see the cloud at that time, click a word to see its
          trend), the most-starred repos for the chosen keyword (from --db, a metrics snapshot opened
          read-only) or the corpus's own hot list for the chosen area (from --hot, the pipeline's hot.json:
          ranked by stars gained in 30 days), the most cited posts and what is rising
  sample  writes a made-up log over the corpus's real areas (config/areas.yaml), with feedback on about a
          third of the answers, to try the report on; every entry carries "sample": true

Feedback (POST /feedback: helpful or not, and a comment) is joined to the question it rates by session, so
the developers' report shows which areas and keywords get unhelpful answers and what people wrote. The
users' page does not show feedback.

The report only suggests. It changes neither config/areas.yaml nor the question bank: a person decides.
Reads and writes local files only: no model, no cloud.

Exit codes: 0 done, 2 no ask entries (in the window).
"""
from __future__ import annotations

import argparse
import json
import random
import re
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

from urllib.parse import urlsplit

from agent.content_filter import WITHHELD, blocked_repo, flagged
from agent.demand_fields import keywords, singular

from .domains import snapshot_version

BEHAVIORS = ("answer", "partial", "clarify", "refuse", "error")
KINDS = ("keywords", "repos", "areas")
NONE = "(none recorded)"   # entries without areas: older logs, or questions outside every area
PAGE_DAYS = 30
LEADERS = 10
AREAS_YAML = Path(__file__).resolve().parents[3] / "config" / "areas.yaml"
_FRACTION = re.compile(r"(\.\d{6})\d+")
_REPO_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9._-]{1,100}$")
_AREA_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,60}$")
_SINCE = re.compile(r"^(\d+)d$")


# ---------- reading ----------

def parse_time(value) -> datetime | None:
    """An RFC 3339 time as Cloud Logging writes it (nanoseconds, Z) as an aware datetime, or None."""
    if not isinstance(value, str) or not value:
        return None
    try:
        t = datetime.fromisoformat(_FRACTION.sub(r"\1", value.strip()).replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def names(value) -> list[str]:
    """Distinct non-empty strings from a field that may be missing, a string or a list."""
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return []
    return list(dict.fromkeys(v for v in value if isinstance(v, str) and v))


def post_titles(value) -> list[str]:
    """Titles from the posts field: a list of {"title": ...} objects (or plain titles)."""
    if not isinstance(value, list):
        return []
    titles = [p.get("title") if isinstance(p, dict) else p for p in value]
    return list(dict.fromkeys(t for t in titles if isinstance(t, str) and t))


def safe_url(value) -> str:
    """The URL if it is a plain http(s) address, else "": no javascript:, data: or other schemes reach the page."""
    if not isinstance(value, str) or not value or any(c in value for c in ' "<>\'\\`') or len(value) > 500:
        return ""
    try:
        parts = urlsplit(value)
    except ValueError:
        return ""
    return value if parts.scheme in ("http", "https") and parts.netloc else ""


def normalise(e: dict) -> dict:
    """One entry made safe to count and show, whatever wrote it: singular keywords; no keyword, post title or
    comment the content filter flags (a flagged comment becomes its notice); no repo it blocks; repos and areas
    only in their usual form; post links only plain http(s). Applying it twice changes nothing."""
    words = [w for w in dict.fromkeys(singular(w.lower()) for w in names(e.get("keywords"))) if not flagged(w)]
    repos = [r for r in names(e.get("repos")) if _REPO_NAME.match(r) and not blocked_repo(r)]
    areas = [a for a in names(e.get("areas")) if _AREA_ID.match(a)]
    posts = []
    for p in e.get("posts") or [] if isinstance(e.get("posts"), list) else []:
        title = p.get("title") if isinstance(p, dict) else p
        if isinstance(title, str) and title and not flagged(title):
            posts.append({"title": title[:200], "url": safe_url(p.get("url")) if isinstance(p, dict) else ""})
    out = {**e, "keywords": words, "repos": repos, "areas": areas, "posts": posts}
    if isinstance(e.get("comment"), str) and flagged(e["comment"]):
        out["comment"] = WITHHELD
    return out


def read_entries(path: Path | str, event: str = "ask") -> list[dict]:
    """The entries of one event ("ask" or "feedback") in a log file, normalised, each with "_time"
    (datetime or None). Unwraps "jsonPayload"; skips blank lines, lines that are not JSON objects and
    other events."""
    entries = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict):
            continue
        stamp = obj.get("timestamp")
        if isinstance(obj.get("jsonPayload"), dict):
            obj = obj["jsonPayload"]
        if obj.get("event") == event:
            entries.append({**normalise(obj), "_time": parse_time(obj.get("timestamp") or stamp)})
    return entries


def latest(entries: list[dict]) -> datetime | None:
    times = [e["_time"] for e in entries if e.get("_time")]
    return max(times) if times else None


def between(entries: list[dict], start: datetime | None, end: datetime | None) -> list[dict]:
    """Entries with start < time <= end. Entries without a time are kept only when no bound is set."""
    if start is None and end is None:
        return list(entries)
    return [e for e in entries if e.get("_time") and (start is None or e["_time"] > start)
            and (end is None or e["_time"] <= end)]


# ---------- counting ----------

def summarize(entries: list[dict], min_count: int = 5, top: int = 10) -> dict:
    """Counts for a report. An entry that names two areas counts once in each.

    gap_rate = (refused + partial) / asked. `gaps` keeps the areas with at least `min_count`
    questions, highest gap_rate first: a rate from two questions says little."""
    entries = [normalise(e) for e in entries]
    total = len(entries)
    behaviors = Counter(e.get("behavior") if e.get("behavior") in BEHAVIORS else "other" for e in entries)
    calls = [e["llm_calls"] for e in entries
             if isinstance(e.get("llm_calls"), (int, float)) and not isinstance(e.get("llm_calls"), bool)]

    areas: dict[str, dict] = {}
    terms = {k: Counter() for k in ("keywords", "repos", "posts")}
    for e in entries:
        for area in names(e.get("areas")) or [NONE]:
            a = areas.setdefault(area, {"asked": 0, "refused": 0, "partial": 0})
            a["asked"] += 1
            a["refused"] += e.get("behavior") == "refuse"
            a["partial"] += e.get("behavior") == "partial"
        for kind, counter in terms.items():
            counter.update(post_titles(e.get(kind)) if kind == "posts" else names(e.get(kind)))
    for a in areas.values():
        a["gap_rate"] = (a["refused"] + a["partial"]) / a["asked"]

    gaps = sorted((n for n, a in areas.items() if a["asked"] >= min_count),
                  key=lambda n: (-areas[n]["gap_rate"], -areas[n]["asked"], n))
    times = [e["_time"] for e in entries if e.get("_time")]
    return {
        "total": total,
        "first": min(times).isoformat() if times else None,
        "last": max(times).isoformat() if times else None,
        "behaviors": {b: behaviors[b] for b in (*BEHAVIORS, "other") if behaviors[b]},
        "shares": {b: n / total for b, n in behaviors.items()} if total else {},
        "llm_calls": {"total": sum(calls), "mean": sum(calls) / len(calls) if calls else None,
                      "entries": len(calls)},
        "areas": dict(sorted(areas.items(), key=lambda kv: (-kv[1]["asked"], kv[0]))),
        **{f"top_{k}": c.most_common(5 if k == "posts" else top) for k, c in terms.items()},
        "min_count": min_count,
        "gaps": [{"area": n, **areas[n]} for n in gaps],
    }


def trend(entries: list[dict], days: int = 7, now: datetime | None = None, min_count: int = 3,
          top: int = 10) -> dict:
    """The terms asked about more in the last `days` days than in the `days` before.

    rising: count now >= min_count and more than before, largest increase first. A term going from 1 to 3
    is noise, which is what min_count is for. `new` marks a term not seen at all in the period before."""
    entries = [normalise(e) for e in entries]
    now = now or latest(entries)
    if now is None:
        return {"days": days, "now": None, "current": 0, "previous": 0, "rising": {k: [] for k in KINDS}}
    cur = between(entries, now - timedelta(days=days), now)
    prev = between(entries, now - timedelta(days=2 * days), now - timedelta(days=days))
    rising = {}
    for kind in KINDS:
        c = Counter(t for e in cur for t in names(e.get(kind)))
        p = Counter(t for e in prev for t in names(e.get(kind)))
        up = [{"term": t, "now": n, "before": p[t], "change": n - p[t], "new": p[t] == 0}
              for t, n in c.items() if n >= min_count and n > p[t]]
        rising[kind] = sorted(up, key=lambda r: (-r["change"], -r["now"], r["term"]))[:top]
    return {"days": days, "now": now.isoformat(), "current": len(cur), "previous": len(prev), "rising": rising}


def feedback_summary(asks: list[dict], feedback: list[dict], min_count: int = 3, recent: int = 10) -> dict:
    """Feedback joined to the question it rates: the last /ask of the same session at or before it.

    unhelpful_rate per area and keyword over the rated questions that carry it; only terms with at least
    `min_count` ratings are ranked. `comments`: the latest comments on unhelpful answers, for a person to read."""
    asks, feedback = [normalise(a) for a in asks], [normalise(f) for f in feedback]
    sessions: dict[str, list[dict]] = {}
    for a in sorted((a for a in asks if a.get("session_id")), key=lambda a: a.get("_time") or datetime.min.replace(tzinfo=timezone.utc)):
        sessions.setdefault(a["session_id"], []).append(a)
    rated, unmatched = [], 0
    for f in feedback:
        if not isinstance(f.get("helpful"), bool):
            continue
        before = [a for a in sessions.get(f.get("session_id"), [])
                  if f.get("_time") is None or a.get("_time") is None or a["_time"] <= f["_time"]]
        question = before[-1] if before else None
        unmatched += question is None
        rated.append((f, question or {}))
    terms: dict[str, dict[str, list[int]]] = {"areas": {}, "keywords": {}}
    for f, q in rated:
        for kind in terms:
            for t in names(q.get(kind)):
                c = terms[kind].setdefault(t, [0, 0])
                c[0] += 1
                c[1] += not f["helpful"]
    worst = {kind: sorted(({"term": t, "rated": n, "unhelpful": u, "unhelpful_rate": u / n}
                           for t, (n, u) in counts.items() if n >= min_count),
                          key=lambda r: (-r["unhelpful_rate"], -r["rated"], r["term"]))[:10]
             for kind, counts in terms.items()}
    notes = [{"time": f["_time"].isoformat() if f.get("_time") else None, "comment": f["comment"],
              "areas": names(q.get("areas")), "keywords": names(q.get("keywords"))}
             for f, q in rated if not f["helpful"] and isinstance(f.get("comment"), str) and f["comment"].strip()]
    notes.sort(key=lambda n: n["time"] or "", reverse=True)
    unhelpful = sum(not f["helpful"] for f, _ in rated)
    return {"rated": len(rated), "helpful": len(rated) - unhelpful, "unhelpful": unhelpful,
            "unhelpful_rate": unhelpful / len(rated) if rated else None, "unmatched": unmatched,
            "min_count": min_count, "worst_areas": worst["areas"], "worst_keywords": worst["keywords"],
            "comments": notes[:recent]}


# ---------- output ----------

def report(summary: dict, trends: dict | None = None, window: str = "whole log", feedback: dict | None = None) -> str:
    """Plain text for developers."""
    total = summary["total"]
    lines = [f"{total} questions ({window}" + (f", {summary['first'][:10]} to {summary['last'][:10]})"
                                              if summary["first"] else ")")]
    lines.append("behavior: " + ", ".join(f"{b} {n} ({n / total:.0%})" for b, n in summary["behaviors"].items()))
    c = summary["llm_calls"]
    if c["mean"] is not None:
        lines.append(f"model calls: {c['total']} in all, {c['mean']:.2f} per question ({c['entries']} entries)")
    for kind, label in (("keywords", "keywords"), ("repos", "repos named"), ("posts", "posts cited")):
        if summary[f"top_{kind}"]:
            lines += ["", f"{label}, most first:"] + [f"  {t}: {n}" for t, n in summary[f"top_{kind}"]]
    lines += ["", "areas (asked, refused, partial):"]
    lines += [f"  {name}: {a['asked']}, {a['refused']}, {a['partial']}" for name, a in summary["areas"].items()]
    if trends and trends["now"]:
        lines += ["", f"rising: last {trends['days']} days ({trends['current']} questions) "
                      f"against the {trends['days']} before ({trends['previous']})"]
        for kind in KINDS:
            rows = trends["rising"][kind]
            if rows:
                lines.append(f"  {kind}: " + ", ".join(
                    f"{r['term']} {r['before']}->{r['now']}" + (" (new)" if r["new"] else "") for r in rows[:5]))
        if not any(trends["rising"].values()):
            lines.append("  nothing rising above the minimum count")
    if feedback and feedback["rated"]:
        lines += ["", f"feedback: {feedback['rated']} answers rated, {feedback['unhelpful']} not helpful "
                      f"({feedback['unhelpful_rate']:.0%})" + (f", {feedback['unmatched']} without their question"
                                                               if feedback["unmatched"] else "")]
        for kind in ("areas", "keywords"):
            rows = feedback[f"worst_{kind}"][:5]
            if rows:
                lines.append(f"  least helpful {kind} (at least {feedback['min_count']} ratings): " + ", ".join(
                    f"{r['term']} {r['unhelpful']}/{r['rated']}" for r in rows))
        for n in feedback["comments"][:5]:
            where = ", ".join(n["areas"] or n["keywords"][:3]) or "no area"
            lines.append(f"  - {(n['time'] or '')[:10]} [{where}] {n['comment']}")
    lines += ["", f"possible data gaps (areas with at least {summary['min_count']} questions, "
                  "most refused or partial first):"]
    lines += [f"  {g['area']}: {g['gap_rate']:.0%} of {g['asked']}" for g in summary["gaps"]] or ["  none yet"]
    lines += ["", "Suggestions only: a person decides what goes into config/areas.yaml or the question bank."]
    return "\n".join(lines)


def shorten(text: str, limit: int = 100) -> str:
    """A description for a list row: at most `limit` characters, ending in an ellipsis when it was cut."""
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def leaders(db: Path | str, words: list[str], areas: list[str], top: int = LEADERS) -> dict:
    """The most-starred repos for each keyword and area, from a metrics snapshot opened read-only.

    A keyword matches a repo whose name, description or area contains it as a word (plural and "-", "_", "/"
    or a space between the parts allowed). Repos the content filter blocks are left out, and so are the
    descriptions it flags. Returns {"as_of", "data_version", "keywords": {word: rows}, "areas": {area: rows}},
    each row [repo, stars, stars gained in 30 days, description]: stars is the repo's latest total
    (repos.stars_total), and the 30-day count is today's only (a hot or seed row), None for a repo that is
    listed from an earlier day (a retained row keeps the count of the day it was last hot). data_version is
    the release the snapshot says it is (export_meta), so the page and the Domains list can be told apart
    from ones written from another snapshot."""
    import duckdb

    con = duckdb.connect(str(db), read_only=True)
    try:
        base = ("WITH r AS (SELECT t.repo_name, coalesce(max(p.stars_total), max(t.stars)) AS stars, "   # today's total
                "max(t.stars_30d) FILTER (WHERE t.status IN ('hot', 'seed')) AS s30, "   # retained rows keep a stale 30-day count
                "any_value(t.description) AS d, string_agg(DISTINCT t.area, ' ') AS a FROM repo_trends t "
                "LEFT JOIN repos p USING (repo_id) "
                "WHERE t.status IN ('hot', 'seed', 'retained') GROUP BY t.repo_name) "
                "SELECT repo_name, stars, s30, d FROM r WHERE {} ORDER BY stars DESC NULLS LAST, repo_name LIMIT ?")
        as_of = con.execute("SELECT max(measured_at) FROM repo_trends").fetchone()[0]
        version = snapshot_version(con)

        def rows(where: str, arg: str) -> list[list]:
            out = []
            for name, stars, s30, desc in con.execute(base.format(where), [arg, top * 2]).fetchall():
                if not _REPO_NAME.match(name or "") or blocked_repo(name):
                    continue
                out.append([name, stars, s30, "" if not desc or flagged(desc) else shorten(desc)])
            return out[:top]

        match = "regexp_matches(lower(repo_name || ' ' || coalesce(d, '') || ' ' || a), ?)"
        found = {"keywords": {}, "areas": {}}
        for w in words:
            pattern = r"\b" + re.escape(w).replace(r"\-", r"[\s_/-]?") + r"s?\b"
            if (r := rows(match, pattern)):
                found["keywords"][w] = r
        for a in areas:
            if (r := rows("(' ' || a || ' ') LIKE ('% ' || ? || ' %')", a)):
                found["areas"][a] = r
    finally:
        con.close()
    return {"as_of": as_of.date().isoformat() if as_of else None, "data_version": version, **found}


def hot_lists(path: Path | str, top: int = LEADERS) -> dict:
    """Area -> the pipeline's hot list (hot.json, written with the data version), as leader rows:
    [repo, stars, stars gained in 30 days, description], in its rank order, the content filter applied."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    out = {}
    for area, rows in (data.get("hot") or {}).items():
        ranked = sorted(rows, key=lambda r: (r.get("rank") is None, r.get("rank") or 0))
        out[area] = [[r["repo_name"], r.get("stars"), r.get("stars_30d"),
                      "" if not r.get("description") or flagged(r["description"]) else shorten(r["description"])]
                     for r in ranked if _REPO_NAME.match(r.get("repo_name") or "") and not blocked_repo(r["repo_name"])][:top]
    return {"data_version": data.get("data_version"), "generated_at": data.get("generated_at"), "areas": out}


def page_data(entries: list[dict], days: int = PAGE_DAYS, db: Path | str | None = None,
              hot: Path | str | None = None) -> dict:
    """What the page needs for a chart of the last `days` days, and nothing else: per question its time
    (seconds), keywords, areas and post numbers; with `db`, the most-starred repos per keyword and area.
    No behavior, no session, no question text."""
    entries = [normalise(e) for e in entries]
    end = latest(entries)
    if end is None:
        return {"end": None, "days": days, "sample": False, "posts": [], "rows": [], "leaders": None}
    lead = 7          # a week more than the chart shows, so the 7-day window is full from the chart's first point
    posts: dict[str, int] = {}
    links: list[list[str]] = []
    rows = []
    kept = sorted(between(entries, end - timedelta(days=days + lead), end), key=lambda e: e["_time"])
    for e in kept:
        ids = []
        for p in e.get("posts") or []:
            title = p.get("title") if isinstance(p, dict) else p
            if not isinstance(title, str) or not title:
                continue
            if title not in posts:
                posts[title] = len(links)
                links.append([title, safe_url(p.get("url")) if isinstance(p, dict) else ""])
            ids.append(posts[title])
        rows.append([int(e["_time"].timestamp()), names(e.get("keywords")), names(e.get("areas")),
                     list(dict.fromkeys(ids))])
    board = None
    if db:
        board = leaders(db, sorted({w for r in rows for w in r[1]}), sorted({a for r in rows for a in r[2]}))
    if hot:
        lists = hot_lists(hot)
        board = {**(board or {"as_of": None, "keywords": {}}), "areas": lists["areas"], "areas_hot": True,
                 "hot_version": lists["data_version"]}
    return {"end": int(end.timestamp()), "days": days, "sample": any(e.get("sample") for e in kept),
            "posts": links, "rows": rows, "leaders": board}


def page(data: dict) -> str:
    """A self-contained HTML page (no network) with `page_data` embedded as JSON. The logo in its header is
    drawn inline (_LOGO), so the page still loads nothing."""
    return _PAGE.replace("__LOGO__", _LOGO).replace("__DATA__", embed_json(data))


def embed_json(data) -> str:
    """JSON that is safe inside <script>: no "<", ">" or "&" (so no </script> or <!-- can end it early) and no
    U+2028/U+2029 line separators; all of them as \\u escapes, which JSON.parse and JavaScript read back."""
    text = json.dumps(data, separators=(",", ":"), ensure_ascii=False)
    for ch, esc in (("<", "\\u003c"), (">", "\\u003e"), ("&", "\\u0026"), ("\u2028", "\\u2028"), ("\u2029", "\\u2029")):
        text = text.replace(ch, esc)
    return text


# The logo of the page's header: the shapes of src/frontend/public/logo/fomosavior_logo_pill_eyes.svg, copied so the
# page needs no second file (tests/test_demand.py fails when the two differ).
_LOGO = ('<svg class="logo" viewBox="-40 0 1640 340" role="img" aria-label="FOMOsavior"><title>FOMOsavior</title><polyline points="44,302 20,64 140,124" fill="none" stroke="#27D9EE" stroke-width="40" stroke-linejoin="miter"/><circle cx="140" cy="124" r="20" fill="#27D9EE"/><rect x="34" y="184" width="70" height="36" fill="#27D9EE"/><rect x="166" y="120" width="136" height="160" rx="68" fill="none" stroke="#F3F5FA" stroke-width="40"/><rect x="238" y="140" width="44" height="44" fill="#27D9EE"/><polygon points="338.79,290 376.69,173.92 412,221 447.31,173.92 485.21,290 453.65,290 436.69,238.08 412,271 387.31,238.08 370.35,290" fill="#F3F5FA"/><rect x="522" y="120" width="136" height="160" rx="68" fill="none" stroke="#F3F5FA" stroke-width="40"/><rect x="594" y="140" width="44" height="44" fill="#27D9EE"/><path transform="translate(700 100)" d="M0,-36 C6,-24 21,-6 21,10 A21,21 0 0 1 -21,10 C-21,-6 -6,-24 0,-36 Z" fill="#27D9EE"/><path d="M774.48 302.4Q758.16 302.4 745.92 297.24Q733.68 292.08 726.8399999999999 282.96Q720.0 273.84 720.0 261.6H756.0Q756.0 267.36 761.1600000000001 270.84000000000003Q766.32 274.32 774.48 274.32H785.04Q794.88 274.32 800.04 270.72Q805.2 267.12 805.2 260.64Q805.2 254.64 800.6400000000001 251.39999999999998Q796.08 248.16 786.48 246.96L771.12 245.04Q746.4 241.92000000000002 735.12 233.04000000000002Q723.84 224.16 723.84 205.92000000000002Q723.84 186.72 737.04 176.16Q750.24 165.6 775.68 165.6H784.8Q809.04 165.6 823.44 176.16Q837.84 186.72 837.84 204.48000000000002H801.84Q801.84 199.68 797.1600000000001 196.68Q792.48 193.68 784.8 193.68H775.68Q766.8 193.68 762.72 196.68Q758.64 199.68 758.64 205.68Q758.64 211.2 762.36 214.07999999999998Q766.08 216.96 774.24 218.16L790.8 220.32Q815.76 223.44 827.88 232.8Q840.0 242.16 840.0 260.64Q840.0 280.8 826.0799999999999 291.6Q812.16 302.4 785.04 302.4ZM906.96 302.4Q887.04 302.4 875.4 291.6Q863.76 280.8 863.76 262.32Q863.76 242.4 877.56 231.72000000000003Q891.36 221.04000000000002 917.28 221.04000000000002H944.64V211.2Q944.64 203.52 939.24 198.96Q933.84 194.4 924.72 194.4Q916.3199999999999 194.4 910.8 198.24Q905.28 202.07999999999998 904.08 208.8H869.28Q871.44 188.88 886.6800000000001 177.24Q901.92 165.6 925.92 165.6Q951.12 165.6 965.88 177.95999999999998Q980.64 190.32 980.64 211.2V300.0H945.84V278.4H940.08L946.08 270.0Q946.08 284.88 935.4000000000001 293.64Q924.72 302.4 906.96 302.4ZM920.4 276.0Q930.96 276.0 937.8 270.36Q944.64 264.72 944.64 255.6V241.44H918.0Q909.84 241.44 904.8 246.12Q899.76 250.8 899.76 258.48Q899.76 266.64 905.28 271.32Q910.8 276.0 920.4 276.0ZM1045.68 300.0 1002.48 168.0H1039.68L1061.76 242.16Q1063.68 248.88 1065.6 256.8Q1067.52 264.72 1068.48 269.52Q1069.68 264.72 1071.48 256.8Q1073.28 248.88 1074.96 242.4L1096.8 168.0H1133.52L1090.8 300.0ZM1156.8 300.0V267.36H1202.4V200.4H1162.8V168.0H1236.0V267.36H1274.4V300.0ZM1356.0 302.4Q1338.48 302.4 1325.52 295.79999999999995Q1312.56 289.2 1305.48 277.32Q1298.4 265.44 1298.4 249.6V218.4Q1298.4 202.56 1305.48 190.68Q1312.56 178.8 1325.52 172.2Q1338.48 165.6 1356.0 165.6Q1373.76 165.6 1386.6 172.2Q1399.44 178.8 1406.52 190.68Q1413.6 202.56 1413.6 218.4V249.6Q1413.6 265.44 1406.52 277.32Q1399.44 289.2 1386.6 295.79999999999995Q1373.76 302.4 1356.0 302.4ZM1356.0 271.2Q1366.56 271.2 1372.08 265.56Q1377.6 259.92 1377.6 249.6V218.4Q1377.6 207.84 1372.08 202.32Q1366.56 196.8 1356.0 196.8Q1345.68 196.8 1340.04 202.32Q1334.4 207.84 1334.4 218.4V249.6Q1334.4 259.92 1340.04 265.56Q1345.68 271.2 1356.0 271.2ZM1447.68 300.0V168.0H1481.28V193.2H1490.4L1480.08 208.56Q1480.08 187.2 1489.92 176.39999999999998Q1499.76 165.6 1518.72 165.6Q1540.56 165.6 1552.6799999999998 178.8Q1564.8 192.0 1564.8 216.0V226.8H1526.4V218.4Q1526.4 207.60000000000002 1520.52 201.60000000000002Q1514.64 195.60000000000002 1504.8 195.60000000000002Q1494.48 195.60000000000002 1489.08 201.60000000000002Q1483.68 207.60000000000002 1483.68 218.4V300.0Z" fill="#F3F5FA"/><ellipse transform="rotate(-12 1216.8 121.7)" cx="1216.8" cy="121.7" rx="36.8" ry="13.1" fill="none" stroke="#27D9EE" stroke-width="11.4"/></svg>')


# The page. Its colours and header follow the main page (src/frontend/src/styles.css): the same tokens, the same
# <html data-theme> and the same stored choice, so both change together. Edit the look here, then write the page
# again (`report --html`): public/trends.html is this template with the data in it.
_PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="dark light">
<title>Question trends · FOMOsavior</title>
<script>/* the theme before the first paint: the visitor's choice on the main page (same key), else the system's */
(function(){var t=null;try{t=localStorage.getItem("fomo-theme")}catch(e){t=null}
if(t!=="light"&&t!=="dark")t=window.matchMedia&&window.matchMedia("(prefers-color-scheme: light)").matches?"light":"dark";
document.documentElement.setAttribute("data-theme",t)})();</script>
<style>
:root{color-scheme:dark;--bg:#080a10;--surface:#0f141d;--surface-raise:#131a26;--surface-2:#161c28;--surface-3:#1f2737;--line:#242c3c;--line-2:#3a4560;
--fg:#f3f5fa;--fg-2:#cbd2df;--muted:#98a3b8;--accent:#27d9ee;--accent-soft:rgba(39,217,238,.12);--accent-line:rgba(39,217,238,.42);
--warn:#f5b54a;--warn-soft:rgba(245,181,74,.1);--star:#f5c451;
--highlight:inset 0 1px 0 rgba(255,255,255,.045);--shadow-sm:0 1px 2px rgba(0,0,0,.35),0 8px 20px rgba(0,0,0,.2);
--page-w:1240px;--gutter:clamp(16px,3.2vw,40px);
--w1:#27d9ee;--w2:#8ab4ff;--w3:#c4a7ff;--w4:#ffb65c;--w5:#ff8fa3;--w6:#8fe3a2}
:root[data-theme=light]{color-scheme:light;--bg:#f2f5f9;--surface:#fff;--surface-raise:#fff;--surface-2:#f3f6fa;--surface-3:#e7ecf3;--line:#d6dde8;--line-2:#aeb9cb;
--fg:#0b1220;--fg-2:#2b3648;--muted:#55617a;--accent:#0a7c90;--accent-soft:rgba(10,124,144,.1);--accent-line:rgba(10,124,144,.45);
--warn:#8f5200;--warn-soft:rgba(203,128,0,.1);--star:#8a5a00;
--highlight:inset 0 1px 0 rgba(255,255,255,.9);--shadow-sm:0 1px 2px rgba(15,23,42,.06),0 6px 16px rgba(15,23,42,.06);
--w1:#0a7c90;--w2:#1d4ed8;--w3:#6d28d9;--w4:#a84a00;--w5:#be123c;--w6:#15803d}
*,*::before,*::after{box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--bg);color:var(--fg);font:16px/1.55 system-ui,-apple-system,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif}
a{color:inherit}button{font:inherit}
:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.top{background:#080a10;color:#f3f5fa;border-bottom:1px solid #1d2433}
.top-in{max-width:calc(var(--page-w) + 2*var(--gutter));margin:0 auto;padding:14px var(--gutter);display:flex;align-items:center;gap:18px;min-width:0}
.brand{display:inline-flex;flex:none;border-radius:6px}.logo{display:block;height:40px;width:auto}
.top nav{display:flex;align-items:center;gap:8px;margin-left:auto}
.navlink{color:#f3f5fa;text-decoration:none;font-size:15px;font-weight:600;padding:10px 16px;border-radius:999px;white-space:nowrap}
.navlink:hover{background:rgba(255,255,255,.09)}
.icon{display:inline-grid;place-items:center;width:42px;height:42px;padding:0;border:1px solid #2c3549;border-radius:999px;background:transparent;color:#f3f5fa;cursor:pointer}
.icon:hover{background:rgba(39,217,238,.14);border-color:rgba(39,217,238,.5)}
.top :focus-visible{outline-color:#27d9ee}
main{max-width:calc(var(--page-w) + 2*var(--gutter));margin:0 auto;padding:36px var(--gutter) 64px;display:grid;grid-template-columns:minmax(0,1fr);gap:20px}
h1{font-size:clamp(1.75rem,1.2rem + 1.6vw,2.5rem);line-height:1.12;letter-spacing:-.025em;margin:0}
.embed h1{font-size:clamp(1.5rem,1.1rem + 1.1vw,2rem)}
h2{font-size:.75rem;text-transform:uppercase;letter-spacing:.08em;color:var(--muted);margin:0 0 10px;font-weight:700;overflow-wrap:anywhere}
.sub{color:var(--fg-2);margin:8px 0 0;max-width:760px;font-size:1.0625rem}
.note{margin:14px 0 0;padding:12px 16px;border:1px solid var(--warn);border-left-width:4px;border-radius:10px;
background:var(--warn-soft);color:var(--fg);font-size:.94rem;max-width:960px}
.note[hidden]{display:none}.note b{display:block;color:var(--warn)}
.card{background:linear-gradient(180deg,var(--surface-raise),var(--surface));border:1px solid var(--line);border-radius:18px;padding:22px 26px;min-width:0;box-shadow:var(--highlight),var(--shadow-sm)}
.bar{display:flex;flex-wrap:wrap;gap:10px 16px;align-items:center;justify-content:space-between}
.seg{display:inline-flex;max-width:100%;border:1px solid var(--line-2);border-radius:999px;padding:3px;gap:2px;background:var(--surface-2)}
.seg button{font-size:.94rem;border:0;background:transparent;color:var(--muted);padding:7px 16px;min-height:38px;border-radius:999px;cursor:pointer;white-space:nowrap}
.seg button[aria-pressed=true]{background:var(--accent);color:var(--bg);font-weight:700}
#when{color:var(--muted);font-size:.94rem;min-height:1.4em;margin-top:8px}
#cloud{position:relative;height:clamp(250px,50vw,440px);overflow:hidden;margin-top:6px}
#cloud span{position:absolute;left:0;top:0;white-space:nowrap;font-weight:650;line-height:1;cursor:pointer;
transition:transform .55s cubic-bezier(.2,.7,.2,1),font-size .55s,opacity .4s;will-change:transform}
#cloud span:hover{filter:brightness(1.2)}#cloud span.sel{text-decoration:underline;text-underline-offset:5px}
#cloud .empty{position:absolute;inset:0;display:grid;place-items:center;color:var(--muted)}
.tip{position:fixed;pointer-events:none;background:var(--fg);color:var(--bg);font-size:.82rem;padding:6px 9px;border-radius:8px;
opacity:0;transition:opacity .12s;z-index:5;max-width:min(260px,80vw)}
#timeline{margin-top:8px;border-top:1px solid var(--line);padding-top:12px}
#timeline svg{display:block;width:100%;height:150px;cursor:crosshair;touch-action:pan-y}
#tl-head{display:flex;justify-content:space-between;gap:4px 12px;flex-wrap:wrap;font-size:.9rem;color:var(--muted)}
#tl-head b{color:var(--fg)}#tl-head a{color:var(--accent)}
.chips{display:flex;flex-wrap:wrap;gap:6px;min-height:28px;margin-top:8px}
.chip{font-size:.86rem;padding:6px 12px;min-height:32px;border-radius:999px;background:var(--accent-soft);color:var(--fg);border:1px solid transparent;cursor:pointer}
.chip:hover{border-color:var(--accent-line)}.chip i{font-style:normal;color:var(--muted);margin-left:4px}
.grid{display:grid;grid-template-columns:minmax(0,1.25fr) minmax(0,1fr) minmax(0,1fr);gap:20px}
ol{margin:0;padding-left:24px}li{margin:10px 0;overflow-wrap:anywhere}li::marker{color:var(--muted)}
li a{text-decoration:none;border-bottom:1px solid var(--line-2)}li a:hover{border-color:var(--accent);color:var(--accent)}
.n{color:var(--muted);font-size:.88rem;margin-left:6px;white-space:nowrap}
.stars{color:var(--star);font-size:.88rem;margin-left:6px;white-space:nowrap;font-variant-numeric:tabular-nums}
.desc{display:block;color:var(--muted);font-size:.86rem;line-height:1.4;margin-top:2px}
.up{color:var(--w4);font-size:.88rem;margin-left:6px;white-space:nowrap}.muted{color:var(--muted)}
.foot{font-size:.84rem;color:var(--muted);margin:12px 0 0}
svg text{fill:var(--muted);font-size:11px}
.embed .top{display:none}.embed body{background:transparent}.embed main{padding:8px 0 0}
@media (max-width:900px){.grid{grid-template-columns:minmax(0,1fr)}}
@media (max-width:720px){.top-in{padding:10px 14px;gap:8px}.top nav{gap:6px}.logo{height:22px}.navlink{padding:9px 8px;font-size:14px}.icon{width:38px;height:38px}main{padding:20px 14px 40px}.embed main{padding:6px 0 0}
.card{padding:16px}.bar{gap:8px}.seg{display:flex;width:100%}.seg button{flex:1;padding:6px 8px}}
@media (max-width:359px){.logo{height:20px}}
@media (pointer:coarse){.seg button{min-height:40px}.icon{width:44px;height:44px}.navlink{min-height:44px;display:inline-flex;align-items:center}.chip{min-height:38px}}
@media (prefers-reduced-motion:reduce){*,*::before,*::after{transition:none!important}}
</style></head><body>
<header class="top"><div class="top-in"><a class="brand" href="/">__LOGO__</a><nav aria-label="Site"><a class="navlink" href="/">Ask a question</a><button class="icon" id="theme" type="button" aria-label="Switch theme"></button></nav></div></header>
<main>
<header><h1>Question trends</h1>
<p class="sub" id="sub">What people have been asking FOMOsavior about, and the projects behind it.</p><p class="note" id="sample" role="note" hidden></p></header>
<section class="card">
  <div class="bar">
    <span class="seg" id="kind"><button data-v="keywords" aria-pressed="true">Keywords</button><button data-v="areas" aria-pressed="false">Areas</button></span>
    <span class="seg" id="win"><button data-v="24" aria-pressed="false">24 hours</button><button data-v="72" aria-pressed="false">3 days</button><button data-v="168" aria-pressed="true">7 days</button></span>
  </div>
  <div id="when"></div>
  <div id="cloud"></div>
  <div id="timeline">
    <div id="tl-head"><span id="tl-title"></span><span>Past 30 days · hover or drag to travel in time · pick a word to follow it</span></div>
    <svg id="chart" viewBox="0 0 800 150" preserveAspectRatio="none" role="img" aria-label="Timeline"></svg>
    <div class="chips" id="chips"></div>
  </div>
</section>
<div class="grid">
  <section class="card"><h2 id="lead-title">Most-starred repos</h2><ol id="leaders"></ol><p class="foot" id="lead-foot"></p></section>
  <section class="card"><h2>Most cited posts</h2><ol id="posts"></ol></section>
  <section class="card"><h2 id="rising-title">Rising</h2><ol id="rising"></ol></section>
</div>
<p class="foot" id="prov"></p>
</main><div class="tip" id="tip"></div>
<script>
const D = __DATA__;
// ?embed: shown in a frame at the foot of the main page, which needs no way back and wants to know the height
const EMBED = new URLSearchParams(location.search).has("embed");
if (EMBED) document.documentElement.classList.add("embed");
const IDX = {keywords:1, areas:2};
const $ = s => document.querySelector(s);
const ROWS = D.rows, T = ROWS.map(r => r[0]), H = 3600;
const PAL = ["--w1","--w2","--w3","--w4","--w5","--w6"];
let kind = "keywords", win = 168, end = D.end, sel = null, raf = 0;
// a made-up log (training.demand sample) is never shown as what visitors asked: the page says so in full view
if (D.sample){ const n = $("#sample"); n.hidden = false;
  n.innerHTML = "<b>Demo preview · simulated questions.</b><span>The questions and cited posts on this page are generated "
    + "samples, not real visitor activity." + (D.leaders && D.leaders.as_of ? " The repos and their star counts are real "
    + "data, as of " + esc(D.leaders.as_of) + "." : "") + "</span>";
  $("#sub").textContent = "What a question-trends report shows, drawn from a simulated sample of questions."; }
if (D.leaders && D.leaders.data_version) $("#prov").textContent = "Repos and star counts: data release " + D.leaders.data_version +
  (D.leaders.as_of ? ", as of " + D.leaders.as_of : "") + ".";

function lower(t){ let a=0,b=T.length; while(a<b){ const m=(a+b)>>1; if(T[m]<=t) a=m+1; else b=m; } return a; }
function slice(e, hours){ return ROWS.slice(lower(e - hours*H), lower(e)); }
function count(rows, i){ const c=new Map(); rows.forEach(r => r[i].forEach(x => c.set(x,(c.get(x)||0)+1))); return c; }
function topN(c, n){ return [...c].sort((a,b) => b[1]-a[1] || String(a[0]).localeCompare(String(b[0]))).slice(0,n); }
// dates in English whatever the browser's language (the rest of the page is English): "Dec 13, 12:11 PM"
function fmt(t, withHour){ const d=new Date(t*1000); return d.toLocaleDateString("en-US",{month:"short",day:"numeric"}) +
  (withHour ? ", " + d.toLocaleTimeString("en-US",{hour:"numeric",minute:"2-digit"}) : ""); }
function esc(s){ return String(s).replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c])); }
function color(t){ let h=0; for (const ch of String(t)) h=(h*31+ch.charCodeAt(0))>>>0; return `var(${PAL[h%PAL.length]})`; }
const isUrl = u => typeof u === "string" && /^https?:\/\/[^\s"'<>`]+$/i.test(u);
const isRepo = n => typeof n === "string" && /^[A-Za-z0-9][A-Za-z0-9-]*\/[A-Za-z0-9._-]+$/.test(n);
function k(n){ return n == null ? "" : n >= 1000 ? (n/1000).toFixed(n >= 10000 ? 0 : 1) + "k" : String(n); }
const label = {24:"past 24 hours", 72:"past 3 days", 168:"past 7 days"};
function pick(t){ sel = sel === t ? null : t; draw(); }

// ---------- word cloud: placed on a spiral from the centre, size proportional to the number of questions ----------
const cloud = $("#cloud"), spans = new Map(), ctx = document.createElement("canvas").getContext("2d");
let shown = [];
function drawCloud(){
  const terms = topN(count(slice(end, win), IDX[kind]), 55); shown = terms;
  const W = cloud.clientWidth, Hh = cloud.clientHeight, cx = W/2, cy = Hh/2;
  const max = terms.length ? terms[0][1] : 1, big = Math.min(70, W/7), small = 12;
  const placed = [], keep = new Set();
  for (const [t, n] of terms){
    const f = small + (big - small) * n / max;
    ctx.font = `650 ${f}px system-ui,-apple-system,"Segoe UI",Roboto,sans-serif`;
    const w = ctx.measureText(t).width + 4, h = f * 1.02;
    let spot = null;
    for (let i = 0; i < 4000 && !spot; i++){
      const a = i * 0.11, r = 2.2 * a;
      const x = cx + r * Math.cos(a) * (W / Hh) * 0.85 - w/2, y = cy + r * Math.sin(a) - h/2;
      if (x < 2 || y < 2 || x + w > W - 2 || y + h > Hh - 2) continue;
      if (placed.every(p => x + w < p.x || p.x + p.w < x || y + h < p.y || p.y + p.h < y)) spot = {x, y, w, h};
    }
    if (!spot) continue;
    placed.push(spot); keep.add(t);
    let s = spans.get(t);
    if (!s){ s = document.createElement("span"); s.textContent = t; s.style.opacity = 0; cloud.appendChild(s); spans.set(t, s);
      s.style.transform = `translate(${cx - w/2}px,${cy - h/2}px)`;
      s.onclick = () => pick(t);
      s.onmousemove = ev => tip(ev, `<b>${esc(t)}</b> · ${s.dataset.n} question${s.dataset.n == 1 ? "" : "s"}`);
      s.onmouseleave = () => tip(); }
    s.dataset.n = n; s.style.color = color(t); s.style.fontSize = f + "px";
    s.classList.toggle("sel", t === sel);
    requestAnimationFrame(() => { s.style.opacity = 0.62 + 0.38 * n / max; s.style.transform = `translate(${spot.x}px,${spot.y}px)`; });
  }
  for (const [t, s] of spans) if (!keep.has(t)){ spans.delete(t); s.style.opacity = 0; setTimeout(() => s.remove(), 420); }
  let empty = cloud.querySelector(".empty");
  if (!terms.length){ if (!empty){ empty = document.createElement("div"); empty.className = "empty"; cloud.appendChild(empty); }
    empty.textContent = "No questions in this window."; } else if (empty) empty.remove();
  $("#when").textContent = `${label[win]}, up to ${fmt(end, true)}`;
  $("#chips").innerHTML = terms.slice(0, 5).map(([t, n]) => `<button class="chip" data-t="${esc(t)}">${esc(t)}<i>${n}</i></button>`).join("");
  document.querySelectorAll("#chips .chip").forEach(b => b.onclick = () => pick(b.dataset.t));
}

// ---------- timeline: questions (or the chosen word) in the chosen window, every 6 hours ----------
// the drawing is as wide as the chart is on the screen, so dates and the marker keep their shape on a phone
const svg = $("#chart"), VH = 150, PAD = 16;
let VW = 800;
let pts = [];
function series(){
  // start where the window is full: a log younger than 30 days + the window would otherwise begin with a false climb
  const start = Math.max(D.end - D.days * 86400, T[0] + win * H), step = 6 * H, out = [];
  const selTimes = sel ? ROWS.filter(r => r[IDX[kind]].includes(sel)).map(r => r[0]) : null;
  const inWin = (arr, a, b) => { let lo=0,hi=arr.length; while(lo<hi){const m=(lo+hi)>>1; if(arr[m]<=a) lo=m+1; else hi=m;} let i=lo, n=0; while(i<arr.length && arr[i]<=b){n++;i++;} return n; };
  for (let t = D.end; t >= start || !out.length; t -= step)      // back from the latest question, so the last point is "now"
    out.unshift({t, total: lower(t) - lower(t - win*H), word: selTimes ? inWin(selTimes, t - win*H, t) : null});
  return out;
}
function drawChart(){
  VW = Math.max(240, Math.round(svg.getBoundingClientRect().width) || 800);
  svg.setAttribute("viewBox", `0 0 ${VW} ${VH}`);
  pts = series();
  const key = sel ? "word" : "total", maxT = Math.max(1, ...pts.map(p => p.total)), maxW = Math.max(1, ...pts.map(p => p[key]));
  const x = i => PAD + i * (VW - 2*PAD) / Math.max(1, pts.length - 1);
  const y = (v, m) => VH - 22 - v * (VH - 40) / m;
  const line = (kk, m) => pts.map((p,i) => `${i?"L":"M"}${x(i).toFixed(1)},${y(p[kk], m).toFixed(1)}`).join("");
  const area = d => `${d}L${x(pts.length-1)},${VH-22}L${x(0)},${VH-22}Z`;
  let cur = pts.findIndex(p => p.t >= end - 1); if (cur < 0) cur = pts.length - 1;
  const ticks = [0, Math.floor(pts.length/2), pts.length-1].map(j => `<text x="${x(j)}" y="${VH-5}" text-anchor="${j?(j===pts.length-1?"end":"middle"):"start"}">${fmt(pts[j].t)}</text>`).join("");
  svg.innerHTML = `<defs><linearGradient id="g" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="var(--accent)" stop-opacity=".35"/><stop offset="1" stop-color="var(--accent)" stop-opacity="0"/></linearGradient></defs>
    <path d="${area(line("total", maxT))}" fill="url(#g)" opacity="${sel ? .35 : 1}"/>
    <path d="${line("total", maxT)}" fill="none" stroke="var(--accent)" stroke-width="${sel?1:2}" opacity="${sel?.4:1}" vector-effect="non-scaling-stroke"/>
    ${sel ? `<path d="${line("word", maxW)}" fill="none" stroke="${color(sel)}" stroke-width="2.5" vector-effect="non-scaling-stroke"/>` : ""}
    <line x1="${x(cur)}" x2="${x(cur)}" y1="10" y2="${VH-22}" stroke="var(--fg)" stroke-opacity=".35" stroke-dasharray="3 3" vector-effect="non-scaling-stroke"/>
    <circle cx="${x(cur)}" cy="${y(pts[cur][key], sel ? maxW : maxT)}" r="4" fill="${sel ? color(sel) : "var(--accent)"}"/>${ticks}`;
  const p = pts[cur];
  $("#tl-title").innerHTML = sel
    ? `<b>${esc(sel)}</b>: ${p.word} question${p.word==1?"":"s"} in the ${label[win]} up to ${fmt(p.t, true)} · <a href="#" id="clear">show all</a>`
    : `<b>${p.total}</b> questions in the ${label[win]} up to ${fmt(p.t, true)}`;
  const c = $("#clear"); if (c) c.onclick = ev => { ev.preventDefault(); sel = null; draw(); };
}
svg.addEventListener("pointermove", ev => {
  const r = svg.getBoundingClientRect(), f = (ev.clientX - r.left) / r.width;
  const i = Math.min(pts.length - 1, Math.max(0, Math.round((f * VW - PAD) / (VW - 2*PAD) * (pts.length - 1))));
  if (pts[i].t !== end){ end = pts[i].t; cancelAnimationFrame(raf); raf = requestAnimationFrame(draw); }
});
svg.addEventListener("pointerleave", () => { end = D.end; draw(); });

// ---------- leaderboard, posts, rising ----------
function drawLists(){
  const word = sel || (shown[0] && shown[0][0]);
  const L = D.leaders, rows = L && word ? (L[kind] || {})[word] : null;
  const hotList = kind === "areas" && L && L.areas_hot;
  $("#lead-title").textContent = word ? (hotList ? `Hottest in ${word}` : `Most-starred repos: ${word}`) : "Most-starred repos";
  $("#leaders").innerHTML = rows && rows.length ? rows.filter(([name]) => isRepo(name)).map(([name, stars, s30, desc]) =>
      `<li><a href="https://github.com/${encodeURI(name)}" target="_blank" rel="noopener noreferrer">${esc(name)}</a><span class="stars">&#9733; ${k(stars)}</span>` +
      (s30 ? `<span class="n">+${k(s30)} in 30 days</span>` : "") + (desc ? `<span class="desc">${esc(desc)}</span>` : "") + `</li>`).join("")
    : `<li class="muted">${L ? "No tracked repo matches this word." : "Star counts are not included in this build."}</li>`;
  $("#lead-foot").textContent = hotList ? "The corpus's hot list: ranked by stars gained in the last 30 days." + (L.as_of ? ` Stars as of ${L.as_of}.` : "")
    : L && L.as_of ? `Click a word to change the list. Stars as of ${L.as_of}.` : "";
  const ps = topN(count(slice(end, win), 3), 5);
  $("#posts").innerHTML = ps.length ? ps.map(([i, n]) => { const [title, url] = D.posts[i];
    return `<li>${isUrl(url) ? `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(title)}</a>` : esc(title)}<span class="n">${n}&times;</span></li>`; }).join("")
    : `<li class="muted">No posts cited in this window.</li>`;
  const now = count(slice(end, win), IDX[kind]), before = count(slice(end - win*H, win), IDX[kind]);
  const up = [...now].map(([t, n]) => [t, n, before.get(t) || 0]).filter(([, n, b]) => n >= 3 && n > b)
    .sort((a, b) => (b[1]-b[2]) - (a[1]-a[2]) || b[1]-a[1]).slice(0, 6);
  $("#rising-title").textContent = `Rising: ${label[win]} vs. the period before`;
  $("#rising").innerHTML = up.length ? up.map(([t, n, b]) => `<li><a href="#" data-t="${esc(t)}">${esc(t)}</a><span class="up">${b} &rarr; ${n}${b ? "" : " · new"}</span></li>`).join("")
    : `<li class="muted">Nothing rising yet.</li>`;
  document.querySelectorAll("#rising a").forEach(a => a.onclick = ev => { ev.preventDefault(); pick(a.dataset.t); });
}

function tip(ev, html){ const t = $("#tip"); if (!ev){ t.style.opacity = 0; return; }
  t.innerHTML = html; t.style.left = (ev.clientX + 12) + "px"; t.style.top = (ev.clientY + 12) + "px"; t.style.opacity = 1; }
function seg(id, set){ document.querySelectorAll(`#${id} button`).forEach(b => b.onclick = () => {
  document.querySelectorAll(`#${id} button`).forEach(o => o.setAttribute("aria-pressed", o === b)); set(b.dataset.v); draw(); }); }
seg("kind", v => { kind = v; sel = null; }); seg("win", v => { win = +v; });
function draw(){ if (!ROWS.length){ cloud.innerHTML = '<div class="empty">No questions yet.</div>'; return; } drawCloud(); drawChart(); drawLists(); }
let rt; addEventListener("resize", () => { clearTimeout(rt); rt = setTimeout(draw, 150); });
// ---------- theme: shared with the main page (same key); in a frame the main page says when it changes ----------
const SUN = '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>';
const MOON = '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z"/></svg>';
function theme(){ return document.documentElement.getAttribute("data-theme") === "light" ? "light" : "dark"; }
function setTheme(t, keep){ if (t !== "light" && t !== "dark") return;
  document.documentElement.setAttribute("data-theme", t);
  if (keep){ try { localStorage.setItem("fomo-theme", t); } catch (e) { /* applied now, not kept */ } }
  const b = $("#theme"), next = t === "dark" ? "light" : "dark";
  b.innerHTML = t === "dark" ? SUN : MOON; b.setAttribute("aria-label", `Switch to ${next} theme`); b.title = `Switch to ${next} theme`; }
$("#theme").onclick = () => setTheme(theme() === "dark" ? "light" : "dark", true);
addEventListener("storage", ev => { if (ev.key === "fomo-theme") setTheme(ev.newValue, false); });
addEventListener("message", ev => { if (ev.origin === location.origin && ev.data && ev.data.type === "fomo-theme") setTheme(ev.data.theme, false); });
setTheme(theme(), false);
draw();
if (EMBED && window.parent !== window && location.origin !== "null"){
  const send = () => parent.postMessage({type: "fomo-trends-height", height: document.documentElement.scrollHeight}, location.origin);
  new ResizeObserver(send).observe(document.body); send();
}
</script></body></html>
"""


# ---------- sample data ----------

_FALLBACK_AREAS = {
    "llm-agents": ["ai-agents", "llm-agent", "autonomous-agents"],
    "llm-inference": ["llm-inference", "llm-serving", "local-llm", "quantization"],
    "coding-assistants": ["ai-coding", "coding-agent", "code-assistant"],
    "world-models": ["world-model", "video-prediction", "latent-dynamics"],
    "agent-skills-mcp": ["agent-skills", "mcp", "mcp-server"],
}


_SAMPLE_COMMENTS = ["Sample comment: the project I asked about is not tracked.",
                    "Sample comment: the numbers look out of date.", "Sample comment: I wanted a comparison.",
                    "Sample comment: the answer did not say which window it used."]


def sample_areas(path: Path | str | None = AREAS_YAML) -> dict[str, list[str]]:
    """Area -> GitHub topics, from config/areas.yaml (the corpus's real areas), or a small built-in list."""
    try:
        import yaml
        areas = yaml.safe_load(Path(path).read_text(encoding="utf-8"))["areas"]
        found = {name: list(a.get("topics") or []) + list(a.get("keywords") or []) for name, a in areas.items()}
        return {n: t for n, t in found.items() if t} or _FALLBACK_AREAS
    except Exception:            # no file, no PyYAML, or another layout: the sample still works
        return dict(_FALLBACK_AREAS)


def sample(days: int = 30, seed: int = 0, end: datetime | None = None,
           areas: dict[str, list[str]] | None = None) -> list[dict]:
    """A made-up log in Cloud Logging export form, over the corpus's areas. Popularity falls off with an area's
    (random) rank; MCP questions grow through the period and world-model questions jump in the last week and
    are often refused, so the trend and gap parts have something to find. The keywords come from an area's
    GitHub topics through the agent's own extraction (agent/demand_fields.py); post titles say they are samples."""
    rng = random.Random(seed)
    areas = areas or sample_areas()
    end = end or datetime(2026, 12, 13, 18, tzinfo=timezone.utc)
    start = end - timedelta(days=days)
    order = sorted(areas)
    rng.shuffle(order)
    base = {a: 6 / (i + 1) ** 0.8 for i, a in enumerate(order)}
    generic = ["best", "fastest", "production", "beginners", "benchmark", "alternatives", "framework", "open"]
    out = []
    for d in range(days):
        weights = dict(base)
        if "agent-skills-mcp" in weights:
            weights["agent-skills-mcp"] = 0.5 + 4 * d / days
        if "world-models" in weights:
            weights["world-models"] = 5 if d >= days - 7 else 0.2
        for _ in range(rng.randint(14, 24)):
            when = start + timedelta(days=d, minutes=rng.randint(0, 24 * 60 - 1))
            area = rng.choices(list(weights), list(weights.values()))[0]
            gap = 0.5 if area == "world-models" else 0.12
            r = rng.random()
            behavior = "refuse" if r < gap * 0.6 else "partial" if r < gap else rng.choice(["answer"] * 9 + ["clarify"])
            topics = rng.sample(areas[area], min(2, len(areas[area])))
            words = keywords(" ".join(t.replace("-", " ") if t not in ("world-model", "video-prediction") else t
                                      for t in topics) + (" " + rng.choice(generic) if rng.random() < 0.15 else ""))
            posts = [{"title": f"Sample post {i} about {area}", "url": ""}
                     for i in rng.sample(range(1, 4), rng.randint(0, 2))] if base.get(area, 0) > 1 or area == "world-models" else []
            session = f"sample-{len(out)}"
            out.append({"timestamp": when.isoformat().replace("+00:00", "Z"), "severity": "INFO", "jsonPayload": {
                "event": "ask", "sample": True, "session_id": session, "behavior": behavior,
                "llm_calls": rng.choice([1, 2, 2, 3]), "keywords": words, "repos": [],
                "areas": [] if behavior == "refuse" and rng.random() < 0.5 else [area], "posts": posts}})
            if behavior != "clarify" and rng.random() < 0.3:          # about a third of the answers get rated
                good = {"refuse": 0.2, "partial": 0.4}.get(behavior, 0.4 if area == "world-models" else 0.85)
                helpful = rng.random() < good
                note = "" if helpful or rng.random() < 0.4 else rng.choice(_SAMPLE_COMMENTS)
                at = when + timedelta(minutes=rng.randint(1, 10))
                out.append({"timestamp": at.isoformat().replace("+00:00", "Z"), "severity": "INFO", "jsonPayload": {
                    "event": "feedback", "sample": True, "session_id": session, "helpful": helpful, "comment": note}})
    return sorted(out, key=lambda e: e["timestamp"])


# ---------- command line ----------

def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m training.demand", description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("report", help="counts, trend and gaps for a log file")
    r.add_argument("log", type=Path)
    r.add_argument("--since", help="only the last N days before the latest entry, e.g. 7d")
    r.add_argument("--trend-days", type=int, default=7, help="length of the two periods the trend compares")
    r.add_argument("--min-count", type=int, default=5, help="questions an area needs to be ranked as a gap")
    r.add_argument("--json", action="store_true", help="print the summary and trend as JSON")
    r.add_argument("--html", type=Path, help="also write the page for users here (last 30 days of the log)")
    r.add_argument("--db", type=Path, help="metrics snapshot (fomo.duckdb, opened read-only) for the repo lists")
    r.add_argument("--hot", type=Path, help="the pipeline's hot.json: each area's hot list, used for the area lists")
    s = sub.add_parser("sample", help="write a made-up log to try the report on")
    s.add_argument("out", type=Path)
    s.add_argument("--days", type=int, default=30)
    s.add_argument("--seed", type=int, default=0)
    s.add_argument("--areas", type=Path, default=AREAS_YAML, help="areas file the sample draws its topics from")
    args = p.parse_args(argv)

    if args.cmd == "sample":
        rows = sample(args.days, args.seed, areas=sample_areas(args.areas))
        args.out.write_text("".join(json.dumps(e) + "\n" for e in rows), encoding="utf-8")
        print(f"wrote {len(rows)} made-up entries to {args.out}")
        return 0

    for flag, path in (("--db", args.db), ("--hot", args.hot)):
        if path and not path.exists():
            p.error(f"{flag}: no such file {path}")
    all_entries = read_entries(args.log)
    entries, window = all_entries, "whole log"
    if args.since:
        m = _SINCE.match(args.since)
        if not m:
            p.error("--since takes a number of days, e.g. 7d")
        now = latest(all_entries)
        entries = between(all_entries, now - timedelta(days=int(m.group(1))), now) if now else []
        window = f"last {m.group(1)} days"
    if not entries:
        print(f"no /ask entries in {args.log} ({window})", file=sys.stderr)
        return 2
    summary = summarize(entries, min_count=args.min_count)
    trends = trend(all_entries, days=args.trend_days, now=latest(entries))
    rated = read_entries(args.log, "feedback")
    if args.since and entries:
        rated = between(rated, latest(entries) - timedelta(days=int(args.since[:-1])), latest(entries))
    notes = feedback_summary(all_entries, rated)
    print(json.dumps({"summary": summary, "trend": trends, "feedback": notes}, indent=2) if args.json
          else report(summary, trends, window, notes))
    if args.html:
        args.html.write_text(page(page_data(all_entries, db=args.db, hot=args.hot)), encoding="utf-8")
        print(f"\nwrote {args.html}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
