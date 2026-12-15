"""Offline demand report from /ask log lines: what users ask about, how that changes, where the data falls short.

    python -m training.demand report LOG.jsonl [--since 7d] [--min-count 5] [--json]
                                    [--html OUT.html [--db fomo.duckdb] [--hot hot.json] [--projection]]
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
          ranked by stars gained in 30 days), the most cited posts and what is rising; with --projection,
          also a switch (off by default) that shows the followed word's questions projected 1, 3 or 7 days
          ahead (training/forecast.py: statistics computed here, no model)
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
              hot: Path | str | None = None, projection: bool = False) -> dict:
    """What the page needs for a chart of the last `days` days, and nothing else: per question its time
    (seconds), keywords, areas and post numbers; with `db`, the most-starred repos per keyword and area.
    No behavior, no session, no question text. With `projection`, also "projection": the statistical forecast of
    the same rows (training/forecast.py; no model is called)."""
    entries = [normalise(e) for e in entries]
    end = latest(entries)
    if end is None:
        return {"end": None, "days": days, "sample": False, "posts": [], "rows": [], "leaders": None}
    lead = 7          # a week more than the chart shows, so the 7-day window is full from the chart's first point
    posts: dict[str, int] = {}
    links: list[list[str]] = []
    rows = []
    cut = end - timedelta(days=days + lead)
    kept = sorted(between(entries, cut, end), key=lambda e: e["_time"])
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
    data = {"end": int(end.timestamp()), "days": days, "sample": any(e.get("sample") for e in kept),
            "posts": links, "rows": rows, "leaders": board}
    if projection:
        from .forecast import page_projection
        # the log is known to cover the rows from its first question on; from the cut when it goes back further
        earlier = any(e.get("_time") and e["_time"] <= cut for e in entries)
        start = int(cut.timestamp()) if earlier else rows[0][0]
        data["projection"] = page_projection(rows, data["end"], start, data["sample"])
    return data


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
# Layout: a ranked view by default (the most asked words with neutral bars, what is rising) or a word cloud in
# neutral steps; beside it the word followed (the one picked, else the most asked) with its line over 30 days, each
# point a rolling total of the chosen window, and its repos; the cited posts folded away; a plain "demo data" note.
# With D.projection (report --projection) the panel also has the projection switch, off by default (see below).
_PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="dark light">
<title>Question trends · FOMOsavior</title>
<script>/* the theme before the first paint: the visitor's choice on the main page (same key), else the system's */
(function(){var t=null;try{t=localStorage.getItem("fomo-theme")}catch(e){t=null}
if(t!=="light"&&t!=="dark")t=window.matchMedia&&window.matchMedia("(prefers-color-scheme: light)").matches?"light":"dark";
document.documentElement.setAttribute("data-theme",t)})();</script>
<style>
:root{color-scheme:dark;--bg:#07080d;--surface:#0d0f16;--surface-2:#131622;--line:#1d2130;--line-2:#2a2f42;
--fg:#f5f6f9;--fg-2:#b4bbcb;--muted:#8a93a8;--accent:#22e4f0;--accent-ink:#04161a;--accent-soft:rgba(34,228,240,.12);--warn:#f5b544;
--mono:ui-monospace,"SF Mono",SFMono-Regular,Menlo,Consolas,"Liberation Mono",monospace;
--page-w:1240px;--gutter:clamp(16px,3.2vw,40px);}
:root[data-theme=light]{color-scheme:light;--bg:#f5f6f9;--surface:#fff;--surface-2:#eef0f4;--line:#e3e6ec;--line-2:#cdd2dc;
--fg:#0b0d17;--fg-2:#3a4152;--muted:#5b6478;--accent:#2f5fef;--accent-ink:#fff;--accent-soft:rgba(47,95,239,.12);--warn:#c98a12}
*,*::before,*::after{box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--bg);color:var(--fg);font:16px/1.55 system-ui,-apple-system,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif}
a{color:inherit}button{font:inherit;color:inherit}
:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.sr{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}
.top{background:#080a10;color:#f5f6f9;border-bottom:1px solid #1d2130}
.top-in{max-width:calc(var(--page-w) + 2*var(--gutter));margin:0 auto;padding:14px var(--gutter);display:flex;align-items:center;gap:18px;min-width:0}
.brand{display:inline-flex;flex:none;border-radius:6px}.logo{display:block;height:40px;width:auto}
.top nav{display:flex;align-items:center;gap:8px;margin-left:auto}
.navlink{display:inline-flex;align-items:center;min-height:40px;padding:0 14px;border-radius:10px;color:#f5f6f9;font-size:15px;font-weight:600;text-decoration:none;white-space:nowrap}
.navlink:hover{background:rgba(255,255,255,.08)}
.icon{display:inline-grid;place-items:center;width:40px;height:40px;padding:0;border:1px solid #2a2f42;border-radius:10px;background:transparent;color:#f5f6f9;cursor:pointer}
.icon:hover{background:rgba(255,255,255,.08)}
.top :focus-visible{outline-color:#22e4f0}
main{max-width:calc(var(--page-w) + 2*var(--gutter));margin:0 auto;padding:48px var(--gutter) 72px;display:grid;grid-template-columns:minmax(0,1fr);gap:24px}
h1{margin:0;font-size:clamp(1.75rem,1.2rem + 1.6vw,2.5rem);font-weight:700;line-height:1.15;letter-spacing:-.025em}
.embed h1{font-size:clamp(24px,1.1rem + 1vw,30px);letter-spacing:-.02em}
h2{margin:0;font-size:15px;font-weight:700}
.sub{margin:6px 0 0;color:var(--fg-2);font-size:15px}
.sub[hidden],.demo[hidden],[hidden]{display:none}
.demo{display:flex;flex-wrap:wrap;align-items:baseline;gap:6px 14px;max-width:980px;margin:14px 0 0;padding:12px 16px;border:1px solid var(--line);border-radius:12px;background:var(--surface-2);color:var(--fg-2);font-size:14px}
.demo p{margin:0}
.demo-label{display:inline-flex;align-items:center;gap:8px;color:var(--fg);font-family:var(--mono);font-size:12px;letter-spacing:.08em;text-transform:uppercase;white-space:nowrap}
.dot{width:8px;height:8px;border-radius:50%;background:var(--warn)}
.bar{display:flex;flex-wrap:wrap;align-items:center;gap:10px}
.seg{display:inline-flex;max-width:100%;padding:3px;gap:2px;border:1px solid var(--line-2);border-radius:10px}
.seg button{min-height:36px;padding:0 14px;border:0;border-radius:7px;background:transparent;color:var(--fg-2);font-size:14px;white-space:nowrap;cursor:pointer}
.seg button:hover{background:var(--surface-2);color:var(--fg)}
.seg button[aria-pressed=true]{background:var(--accent-soft);color:var(--accent);font-weight:700}
#when{color:var(--muted);font-family:var(--mono);font-size:13px}
.cols{display:grid;grid-template-columns:minmax(0,1.1fr) minmax(0,1fr);gap:24px;align-items:start}
.col{display:grid;gap:24px;min-width:0}
.panel{min-width:0;padding:22px 24px;border:1px solid var(--line);border-radius:16px;background:var(--surface)}
.panel-head{display:flex;flex-wrap:wrap;align-items:baseline;justify-content:space-between;gap:4px 12px;margin:0 0 6px}
.meta{color:var(--muted);font-family:var(--mono);font-size:12px}
.later{margin-top:28px}
ol.rank,ol.rise,ol.repos{margin:0;padding:0;list-style:none}
.row{display:grid;align-items:center;gap:12px;width:100%;min-height:44px;padding:8px 6px;border:0;border-bottom:1px solid var(--line);border-radius:0;background:none;text-align:left;cursor:pointer}
.rank .row{grid-template-columns:28px minmax(0,1fr) minmax(56px,32%) 36px}
.rise .row{grid-template-columns:minmax(0,1fr) auto 56px}
.row:hover{background:var(--surface-2)}
.rk{color:var(--muted);font-family:var(--mono);font-size:12px}
.kw-name{overflow:hidden;font-family:var(--mono);font-size:14px;text-overflow:ellipsis;white-space:nowrap}
.row.on .kw-name{color:var(--accent);font-weight:600}
.track{height:4px;border-radius:2px;background:var(--line)}
.fill{display:block;height:100%;border-radius:2px;background:var(--muted)}
.row.on .fill{background:var(--accent)}
.num{font-family:var(--mono);font-size:13px;text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
.was{color:var(--fg-2)}
.chg{font-family:var(--mono);font-size:13px;text-align:right}
.pos{color:var(--accent)}.flat{color:var(--muted)}
.new{display:inline-block;padding:0 8px;border:1px solid var(--accent);border-radius:999px;color:var(--accent);font-size:12px;line-height:20px}
.none{padding:10px 0;color:var(--muted);font-size:14px}
#cloud{position:relative;height:clamp(250px,36vw,400px);overflow:hidden}
#cloud span{position:absolute;left:0;top:0;border-radius:4px;font-weight:650;line-height:1;white-space:nowrap;cursor:pointer;
transition:transform .55s cubic-bezier(.2,.7,.2,1),font-size .55s,opacity .4s;will-change:transform}
#cloud .f1{color:var(--muted)}#cloud .f2{color:var(--fg-2)}#cloud .f3{color:var(--fg)}#cloud .sel{color:var(--accent)}
#cloud .empty{position:absolute;inset:0;display:grid;place-items:center;color:var(--muted)}
.tip{position:fixed;z-index:5;max-width:min(260px,80vw);padding:6px 9px;border-radius:8px;background:var(--fg);color:var(--bg);font-size:.82rem;opacity:0;pointer-events:none;transition:opacity .12s}
.kicker{color:var(--muted);font-family:var(--mono);font-size:12px;letter-spacing:.08em;text-transform:uppercase}
.kw{margin:2px 0 0;color:var(--accent);font-family:var(--mono);font-size:24px;font-weight:600;overflow-wrap:anywhere}
.kw-count{margin:2px 0 0;color:var(--fg-2);font-size:14px}
#timeline{margin-top:18px}
#tl-head{display:flex;flex-wrap:wrap;justify-content:space-between;gap:2px 12px;color:var(--muted);font-size:13px}
#tl-head b{color:var(--fg);font-weight:600}
#timeline svg{display:block;width:100%;height:150px;margin-top:6px;cursor:crosshair;touch-action:pan-y}
#chart .grid{stroke:var(--line);stroke-width:1}
#chart .area{fill:var(--accent);opacity:.12}
#chart .line{fill:none;stroke:var(--accent);stroke-width:2}
#chart .cursor{stroke:var(--fg);stroke-opacity:.35;stroke-dasharray:3 3}
#chart .dot{fill:var(--accent)}
svg text{fill:var(--muted);font-family:var(--mono);font-size:11px}
.repos-head,.repos li{display:grid;grid-template-columns:minmax(0,1fr) 72px 64px;gap:12px}
.repos-head{margin:22px 0 0;padding-bottom:6px;border-bottom:1px solid var(--line);color:var(--muted);font-family:var(--mono);font-size:11px;letter-spacing:.06em;text-transform:uppercase}
.repos-head span+span{text-align:right}
.repos li{align-items:baseline;padding:10px 0;border-bottom:1px solid var(--line)}
.repos li.none{display:block}
.repo{font-family:var(--mono);font-size:14px;text-decoration:none;overflow-wrap:anywhere}
.repo:hover,.repo:focus-visible{text-decoration:underline}
.desc{display:-webkit-box;margin-top:2px;overflow:hidden;color:var(--muted);font-size:13px;line-height:1.4;-webkit-box-orient:vertical;-webkit-line-clamp:2}
.stars,.g{font-family:var(--mono);font-size:13px;text-align:right;white-space:nowrap;font-variant-numeric:tabular-nums}
.stars{color:var(--fg-2)}.g.pos{color:var(--accent)}.g.flat,.g.none{color:var(--muted)}
.link-btn{min-height:36px;margin-top:10px;padding:0;border:0;background:none;color:var(--fg);font-size:14px;font-weight:600;text-decoration:underline;text-decoration-color:var(--line-2);text-underline-offset:3px;cursor:pointer}
.link-btn:hover{text-decoration-color:currentColor}
.foot{margin:10px 0 0;color:var(--muted);font-size:13px}
details.posts{padding-top:12px;border-top:1px solid var(--line)}
details.posts summary{display:flex;align-items:center;gap:8px;min-height:36px;color:var(--fg-2);font-weight:600;list-style:none;cursor:pointer}
details.posts summary::-webkit-details-marker{display:none}
details.posts summary::before{content:"+";width:16px;color:var(--muted);font-family:var(--mono)}
details.posts[open] summary::before{content:"\2013"}
#posts{margin:6px 0 0;padding-left:24px;color:var(--fg-2)}#posts li{margin:6px 0;overflow-wrap:anywhere}#posts a{color:var(--fg)}
.n{margin-left:6px;color:var(--muted);font-family:var(--mono);font-size:12px;white-space:nowrap}
.embed .top{display:none}.embed body{background:transparent}.embed main{padding:8px 0 0}
.proj-bar{display:flex;flex-wrap:wrap;align-items:center;gap:10px;margin-top:14px}
.switch{display:inline-flex;align-items:center;gap:10px;min-height:36px;padding:0 14px 0 8px;border:1px solid var(--line-2);border-radius:999px;background:transparent;color:var(--fg-2);font-size:14px;font-weight:600;cursor:pointer}
.switch:hover{background:var(--surface-2);color:var(--fg)}
.knob{position:relative;flex:none;width:30px;height:18px;border-radius:999px;background:var(--line-2)}
.knob::after{content:"";position:absolute;top:3px;left:3px;width:12px;height:12px;border-radius:50%;background:var(--fg-2);transition:transform .15s}
.switch[aria-checked=true]{border-color:var(--accent);color:var(--fg)}
.switch[aria-checked=true] .knob{background:var(--accent)}
.switch[aria-checked=true] .knob::after{transform:translateX(12px);background:var(--accent-ink)}
#chart .proj{fill:none;stroke:var(--accent);stroke-width:2;stroke-dasharray:6 5}
#chart .band{fill:var(--accent);opacity:.14}
#chart .origin{stroke:var(--fg-2);stroke-width:1}
#chart .dot.pr{fill:var(--surface);stroke:var(--accent);stroke-width:2}
.legend{display:flex;flex-wrap:wrap;gap:4px 16px;margin-top:6px;color:var(--muted);font-size:12px}
.legend span{display:inline-flex;align-items:center;gap:6px}
.legend i{display:inline-block;width:18px;height:0;border-top:2px solid var(--accent)}
.legend .lg-p i{border-top-style:dashed}
.legend .lg-b i{height:10px;border:0;background:var(--accent);opacity:.25}
.proj-sum{display:grid;gap:8px;margin-top:12px;padding:12px 14px;border:1px solid var(--line);border-radius:12px;background:var(--surface-2);color:var(--fg-2);font-size:14px}
.proj-sum .r{display:grid;grid-template-columns:120px minmax(0,1fr);gap:10px;align-items:baseline}
.proj-sum .k{color:var(--muted);font-family:var(--mono);font-size:11px;letter-spacing:.06em;text-transform:uppercase}
.proj-sum b{color:var(--fg);font-family:var(--mono);font-variant-numeric:tabular-nums}
.trend{display:inline-block;padding:0 8px;border:1px solid var(--line-2);border-radius:999px;color:var(--fg);font-size:12px;font-weight:600;line-height:20px}
.why{color:var(--muted);font-size:13px}
.proj-note{margin:10px 0 0;color:var(--muted);font-size:13px}
.proj-note p{margin:0}
details.method{margin-top:4px}
details.method summary{display:flex;align-items:center;min-height:36px;color:var(--fg-2);font-weight:600;cursor:pointer}
details.method p{margin:6px 0;color:var(--fg-2);line-height:1.5}
details.method b{color:var(--fg)}
.proj-bar[hidden],.seg[hidden],.legend[hidden],.legend [hidden],.proj-sum[hidden],.proj-note[hidden]{display:none}
@media (max-width:900px){.cols{grid-template-columns:minmax(0,1fr)}}
@media (max-width:720px){.top-in{padding:10px 14px;gap:8px}.top nav{gap:6px}.logo{height:22px}.navlink{padding:0 10px;font-size:14px}.icon{width:38px;height:38px}main{padding:24px 14px 48px}.embed main{padding:6px 0 0}
.panel{padding:16px}.bar{gap:8px}.seg{display:flex;width:100%}.seg button{flex:1;padding:0 8px}.proj-sum .r{grid-template-columns:minmax(0,1fr);gap:2px}}
@media (max-width:359px){.logo{height:20px}}
@media (pointer:coarse){.seg button{min-height:44px}.icon{width:44px;height:44px}.navlink{min-height:44px}.row{min-height:48px}.link-btn{min-height:44px}details.posts summary{min-height:44px}.switch{min-height:44px}details.method summary{min-height:44px}}
@media (prefers-reduced-motion:reduce){*,*::before,*::after{transition:none!important}}
</style></head><body>
<header class="top"><div class="top-in"><a class="brand" href="/">__LOGO__</a><nav aria-label="Site"><a class="navlink" href="/">Ask a question</a><button class="icon" id="theme" type="button" aria-label="Switch theme"></button></nav></div></header>
<main>
<header><h1>Question trends</h1>
<p class="sub" id="sub">What people have been asking FOMOsavior about, and the projects behind it.</p>
<div class="demo" id="sample" role="note" hidden><span class="demo-label"><span class="dot" aria-hidden="true"></span>Demo data</span><p id="sample-text"></p></div></header>
<div class="bar">
  <span class="seg" id="view" role="group" aria-label="View"><button type="button" data-v="ranked" aria-pressed="true">Ranked</button><button type="button" data-v="cloud" aria-pressed="false">Word cloud</button></span>
  <span class="seg" id="kind" role="group" aria-label="Count"><button type="button" data-v="keywords" aria-pressed="true">Keywords</button><button type="button" data-v="areas" aria-pressed="false">Areas</button></span>
  <span class="seg" id="win" role="group" aria-label="Period"><button type="button" data-v="24" aria-pressed="false">24 hours</button><button type="button" data-v="72" aria-pressed="false">3 days</button><button type="button" data-v="168" aria-pressed="true">7 days</button></span>
</div>
<div id="when"></div>
<div class="cols">
  <div class="col">
    <section class="panel">
      <div id="asked-box"><div class="panel-head"><h2 id="asked-title">Most asked</h2><span class="meta" id="asked-meta"></span></div><ol class="rank" id="asked" aria-labelledby="asked-title"></ol></div>
      <div id="cloud-box" hidden><div class="panel-head"><h2>Word cloud</h2><span class="meta" id="cloud-meta"></span></div><div id="cloud"></div></div>
      <div class="later"><div class="panel-head"><h2 id="rising-title">Rising</h2><span class="meta" id="rising-meta"></span></div><ol class="rise" id="rising" aria-labelledby="rising-title"></ol></div>
      <p class="foot">Pick a keyword to follow it.</p>
    </section>
  </div>
  <section class="panel" id="follow" aria-labelledby="kw">
    <span class="kicker">Following</span>
    <h2 class="kw" id="kw"></h2>
    <p class="kw-count" id="kw-count"></p>
    <div class="proj-bar" id="proj-bar" hidden><button type="button" class="switch" id="proj" role="switch" aria-checked="false"><span class="knob" aria-hidden="true"></span>Projection</button><span class="seg" id="hor" role="group" aria-label="Projection horizon" hidden><button type="button" data-v="1" aria-pressed="false" aria-label="Project 1 day ahead">1 day</button><button type="button" data-v="3" aria-pressed="false" aria-label="Project 3 days ahead">3 days</button><button type="button" data-v="7" aria-pressed="true" aria-label="Project 7 days ahead">7 days</button></span></div>
    <div id="timeline">
      <div id="tl-head"><span id="tl-title"></span><span id="tl-note"></span></div>
      <svg id="chart" viewBox="0 0 800 150" preserveAspectRatio="none" role="img" aria-label="Timeline"></svg>
      <div class="legend" id="legend" hidden><span class="lg-h"><i></i>Historical</span><span class="lg-p"><i></i>Projected</span><span class="lg-b" id="lg-band"><i></i>Nominal 80% interval</span></div>
      <div class="proj-sum" id="proj-sum" aria-live="polite" hidden></div>
      <div class="proj-note" id="proj-note" hidden><p id="proj-disc"></p><details class="method"><summary>How this projection works</summary><div id="proj-method"></div></details></div>
    </div>
    <div class="repos-head"><span id="lead-title">Most-starred repos</span><span>Stars</span><span>30 days</span></div>
    <ol class="repos" id="leaders"></ol>
    <button type="button" class="link-btn" id="more" hidden></button>
    <p class="foot" id="lead-foot"></p>
  </section>
</div>
<details class="posts"><summary id="posts-title">Most cited posts</summary><ol id="posts"></ol></details>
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
let view = "ranked", kind = "keywords", win = 168, end = D.end, sel = null, raf = 0, allRepos = false;
// a made-up log (training.demand sample) is never shown as what visitors asked: the page says so in full view
if (D.sample){ $("#sample").hidden = false; $("#sub").hidden = true;
  $("#sample-text").textContent = "Simulated questions and cited posts are for demonstration, not real visitor activity."
    + (D.leaders && D.leaders.as_of ? " Repository metrics are real, as of " + D.leaders.as_of + "." : "");
  $("#posts-title").textContent = "Sample cited posts (simulated)"; }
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
const isUrl = u => typeof u === "string" && /^https?:\/\/[^\s"'<>`]+$/i.test(u);
const isRepo = n => typeof n === "string" && /^[A-Za-z0-9][A-Za-z0-9-]*\/[A-Za-z0-9._-]+$/.test(n);
function k(n){ return n == null ? "" : n >= 1000 ? (n/1000).toFixed(n >= 10000 ? 0 : 1) + "k" : String(n); }
const label = {24:"past 24 hours", 72:"past 3 days", 168:"past 7 days"};
const span = {24:"24-hour", 72:"3-day", 168:"7-day"};
const plural = (n, w) => `${n} ${w}${n == 1 ? "" : "s"}`;
function pick(t){ sel = t; allRepos = false; hov = 0; draw(); }

// what is counted now, and the keyword the panel follows: the one picked, else the most asked; with the projection on,
// the most asked at the last question, so travelling in the past does not swap the word whose projection is shown
function now(){ const c = count(slice(end, win), IDX[kind]), top = topN(c, 10);
  const lead = proj && P && end !== D.end ? topN(count(slice(D.end, win), IDX[kind]), 1) : top;
  return {c, top, word: sel || (lead[0] && lead[0][0]) || null}; }

// ---------- ranked: the most asked words, and what is rising ----------
function drawRanked(s){
  const max = s.top.length ? s.top[0][1] : 1;
  $("#asked-meta").textContent = label[win];
  $("#asked").innerHTML = s.top.length ? s.top.map(([t, n], i) =>
    `<li><button type="button" class="row${t === s.word ? " on" : ""}" data-t="${esc(t)}" aria-pressed="${t === s.word}" aria-label="${esc(t)}, ${plural(n, "question")}">` +
    `<span class="rk">${String(i + 1).padStart(2, "0")}</span><span class="kw-name">${esc(t)}</span>` +
    `<span class="track"><span class="fill" style="width:${(100 * n / max).toFixed(1)}%"></span></span><span class="num">${n}</span></button></li>`).join("")
    : `<li class="none">No questions in this window.</li>`;
  const nowC = s.c, before = count(slice(end - win*H, win), IDX[kind]);
  const up = [...nowC].map(([t, n]) => [t, n, before.get(t) || 0]).filter(([, n, b]) => n >= 3 && n > b)
    .sort((a, b) => (b[1]-b[2]) - (a[1]-a[2]) || b[1]-a[1]).slice(0, 6);
  $("#rising-meta").textContent = `vs the ${label[win].replace("past ", "")} before`;
  $("#rising").innerHTML = up.length ? up.map(([t, n, b]) => { const d = n - b;
    const change = b === 0 ? `<span class="new">new</span>` : d > 0 ? `<span class="pos">+${d}</span>` : `<span class="flat">${d === 0 ? "+0" : "−" + (-d)}</span>`;
    return `<li><button type="button" class="row${t === s.word ? " on" : ""}" data-t="${esc(t)}" aria-pressed="${t === s.word}" aria-label="${esc(t)}, ${b} to ${n}${b === 0 ? ", new" : ""}">` +
      `<span class="kw-name">${esc(t)}</span><span class="num was">${b} → ${n}</span><span class="chg">${change}</span></button></li>`; }).join("")
    : `<li class="none">Nothing rising yet.</li>`;
  document.querySelectorAll("#asked button, #rising button").forEach(b => b.onclick = () => pick(b.dataset.t));
}

// ---------- word cloud (the other view): placed on a spiral from the centre, size by the number of questions ----------
const cloud = $("#cloud"), spans = new Map(), ctx = document.createElement("canvas").getContext("2d");
function drawCloud(s){
  const terms = topN(s.c, 55);
  $("#cloud-meta").textContent = label[win];
  const W = cloud.clientWidth, Hh = cloud.clientHeight, cx = W/2, cy = Hh/2;
  const max = terms.length ? terms[0][1] : 1, big = Math.min(64, W/7), small = 12;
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
    let el = spans.get(t);
    if (!el){ el = document.createElement("span"); el.textContent = t; el.style.opacity = 0; el.tabIndex = 0; el.setAttribute("role", "button");
      cloud.appendChild(el); spans.set(t, el);
      el.style.transform = `translate(${cx - w/2}px,${cy - h/2}px)`;
      el.onclick = () => pick(t);
      el.onkeydown = ev => { if (ev.key === "Enter" || ev.key === " "){ ev.preventDefault(); pick(t); } };
      el.onmousemove = ev => tip(ev, `<b>${esc(t)}</b> · ${plural(el.dataset.n, "question")}`);
      el.onmouseleave = () => tip(); }
    el.dataset.n = n; el.style.fontSize = f + "px";
    el.className = t === s.word ? "sel" : n / max > 0.6 ? "f3" : n / max > 0.3 ? "f2" : "f1";   // neutral by frequency, the followed word in the accent
    el.setAttribute("aria-pressed", String(t === s.word)); el.setAttribute("aria-label", `${t}, ${plural(n, "question")}`);
    requestAnimationFrame(() => { el.style.opacity = 1; el.style.transform = `translate(${spot.x}px,${spot.y}px)`; });
  }
  for (const [t, el] of spans) if (!keep.has(t)){ spans.delete(t); el.style.opacity = 0; setTimeout(() => el.remove(), 420); }
  let empty = cloud.querySelector(".empty");
  if (!terms.length){ if (!empty){ empty = document.createElement("div"); empty.className = "empty"; cloud.appendChild(empty); }
    empty.textContent = "No questions in this window."; } else if (empty) empty.remove();
}

// ---------- the keyword followed: its count, its line over 30 days, its repos ----------
// each point counts the questions in the chosen window (24 hours, 3 or 7 days) up to it, every 6 hours
const svg = $("#chart"), VH = 150, PAD = 16;
let VW = 800, pts = [], chartKey = "", y = () => 0;
function series(word){
  // start where the window is full: a log younger than 30 days + the window would otherwise begin with a false climb
  const start = Math.max(D.end - D.days * 86400, T[0] + win * H), step = 6 * H, out = [];
  const times = word ? ROWS.filter(r => r[IDX[kind]].includes(word)).map(r => r[0]) : T;
  const inWin = (arr, a, b) => { let lo=0,hi=arr.length; while(lo<hi){const m=(lo+hi)>>1; if(arr[m]<=a) lo=m+1; else hi=m;} let i=lo, n=0; while(i<arr.length && arr[i]<=b){n++;i++;} return n; };
  for (let t = D.end; t >= start || !out.length; t -= step)      // back from the latest question, so the last point is "now"
    out.unshift({t, n: inWin(times, t - win*H, t)});
  return out;
}
// ---------- the projection (only when the page was written with --projection, and only when switched on) ----------
// Every number is computed when the page is written (training/forecast.py: statistics, no model); the page only
// draws them. It starts at the last question (the forecast origin) and stays there while the past is travelled.
const P = D.projection || null, DAY = 86400;
let proj = false, hor = 7, hov = 0, ppts = [], band = false;
const num = v => (Math.round(v * 10) / 10).toLocaleString("en-US");
function fmtUTC(t, withHour){ const d = new Date(t*1000); return d.toLocaleDateString("en-US",{month:"short",day:"numeric",timeZone:"UTC"}) +
  (withHour ? ", " + d.toLocaleTimeString("en-US",{hour:"2-digit",minute:"2-digit",hourCycle:"h23",timeZone:"UTC"}) + " UTC" : ""); }
// the followed word's projection in the chosen window: the latest observed total and, for each day ahead, [expected, low, high, label]
function projOf(word){
  if (!P || P.status !== "ok" || !word) return null;
  const t = (P[kind] || {})[word], w = t && t.w[String(win)];
  return w ? {n: t.n, fit: t.fit, last: w.last, p: w.p} : null;
}

// The line is drawn again only when the word, the window, the width or the projection changes; travelling in time
// moves the cursor and its dot (nothing under the pointer is replaced while it hovers). x is by time, so the
// projected days take their share of the width after the last question.
let X = () => 0;
function drawChart(word){
  const width = Math.max(240, Math.round(svg.getBoundingClientRect().width) || 800), f = proj ? projOf(word) : null;
  const key = `${word}|${kind}|${win}|${width}|${f ? hor : 0}`;
  if (key !== chartKey){
    chartKey = key; VW = width;
    svg.setAttribute("viewBox", `0 0 ${VW} ${VH}`);
    pts = series(word);
    ppts = f ? f.p.slice(0, hor).map((q, i) => ({t: D.end + (i + 1) * DAY, n: q[0], lo: q[1], hi: q[2], label: q[3]})) : [];
    band = ppts.length > 0 && !!P.intervals[kind] && ppts.every(q => q.lo != null && q.hi != null);
    const t0 = pts[0].t, t1 = ppts.length ? ppts[ppts.length - 1].t : D.end;
    const max = Math.max(1, ...pts.map(p => p.n), ...ppts.map(q => band ? q.hi : q.n));
    X = t => PAD + (t - t0) * (VW - 2*PAD) / Math.max(1, t1 - t0);
    y = v => VH - 22 - v * (VH - 40) / max;
    const P2 = (t, v) => `${X(t).toFixed(1)},${y(v).toFixed(1)}`;
    const line = pts.map((p, i) => `${i?"L":"M"}${P2(p.t, p.n)}`).join("");
    const grid = [0, 0.5, 1].map(g => { const v = (VH - 22 - g * (VH - 40)).toFixed(1); return `<line class="grid" x1="${PAD}" x2="${VW - PAD}" y1="${v}" y2="${v}" vector-effect="non-scaling-stroke"/>`; }).join("");
    const last = pts[pts.length - 1];
    let ticks, extra = "";
    if (ppts.length){
      const xo = X(D.end), xe = X(t1), dash = `M${P2(D.end, last.n)}` + ppts.map(q => `L${P2(q.t, q.n)}`).join("");
      if (band) extra += `<path class="band" d="M${P2(D.end, last.n)}${ppts.map(q => `L${P2(q.t, q.hi)}`).join("")}` +
        `${ppts.slice().reverse().map(q => `L${P2(q.t, q.lo)}`).join("")}Z"/>`;
      extra += `<line class="origin" x1="${xo.toFixed(1)}" x2="${xo.toFixed(1)}" y1="6" y2="${VH-22}" vector-effect="non-scaling-stroke"/>` +
        `<path class="proj" d="${dash}" vector-effect="non-scaling-stroke"/>`;
      const room = xe - xo >= 90;          // a narrow projection (1 or 3 days) gets no tick of its own at the end
      ticks = `<text x="${X(t0)}" y="${VH-5}" text-anchor="start">${fmt(t0)}</text>` +
        `<text x="${xo}" y="${VH-5}" text-anchor="${room ? "middle" : "end"}">${fmt(D.end)}</text>` +
        (room ? `<text x="${xe}" y="${VH-5}" text-anchor="end">${fmt(t1)}</text>` : "");
    } else {
      ticks = [0, Math.floor(pts.length/2), pts.length-1].map(j => `<text x="${X(pts[j].t)}" y="${VH-5}" text-anchor="${j?(j===pts.length-1?"end":"middle"):"start"}">${fmt(pts[j].t)}</text>`).join("");
    }
    svg.innerHTML = `${grid}<path class="area" d="${line}L${X(last.t)},${VH-22}L${X(t0)},${VH-22}Z"/>
      <path class="line" d="${line}" vector-effect="non-scaling-stroke"/>${extra}
      <line class="cursor" y1="10" y2="${VH-22}" vector-effect="non-scaling-stroke"/><circle class="dot" r="4"/>${ticks}`;
    $("#tl-title").innerHTML = `Questions ${word ? `mentioning <b>${esc(word)}</b>` : "in all"}: a rolling ${span[win]} total, every 6 hours`;
    $("#tl-note").textContent = ppts.length ? `Past ${D.days} days, projected ${plural(hor, "day")} ahead · hover or drag`
      : `Past ${D.days} days · hover or drag to travel in time`;
    const q = ppts[ppts.length - 1];
    svg.setAttribute("aria-label", `Questions ${word ? "mentioning " + word : ""} in each ${span[win]} window over the past ${D.days} days` +
      (q ? `; projected ${plural(hor, "day")} ahead: about ${num(q.n)}` + (band ? ` (nominal ${Math.round(P.level * 100)}% interval ${q.lo} to ${q.hi})` : "") : ""));
  }
  const c = svg.querySelector(".cursor"), d = svg.querySelector(".dot");
  let cx, cy;
  if (hov && ppts[hov - 1]){ cx = X(ppts[hov - 1].t); cy = y(ppts[hov - 1].n); d.setAttribute("class", "dot pr"); }
  else { let cur = pts.findIndex(p => p.t >= end - 1); if (cur < 0) cur = pts.length - 1;
    cx = X(pts[cur].t); cy = y(pts[cur].n); d.setAttribute("class", "dot"); }
  c.setAttribute("x1", cx); c.setAttribute("x2", cx);
  d.setAttribute("cx", cx); d.setAttribute("cy", cy);
}
// The pointer travels in the past as before; over the projected days it shows a projected value and the rest of the
// page stays at the last question (nothing is observed there).
svg.addEventListener("pointermove", ev => {
  const r = svg.getBoundingClientRect(), px = (ev.clientX - r.left) / r.width * VW;
  const t0 = pts[0].t, t1 = ppts.length ? ppts[ppts.length - 1].t : D.end;
  const t = t0 + (px - PAD) / (VW - 2*PAD) * (t1 - t0);
  const ahead = ppts.length && t > D.end ? Math.min(ppts.length, Math.round((t - D.end) / DAY)) : 0;
  if (ahead > 0){
    if (hov !== ahead || end !== D.end){ hov = ahead; end = D.end; cancelAnimationFrame(raf); raf = requestAnimationFrame(draw); }
    return;
  }
  const i = Math.min(pts.length - 1, Math.max(0, Math.round((t - t0) / (6 * H))));
  if (pts[i] && (pts[i].t !== end || hov)){ hov = 0; end = pts[i].t; cancelAnimationFrame(raf); raf = requestAnimationFrame(draw); }
});
svg.addEventListener("pointerleave", () => { end = D.end; hov = 0; draw(); });

function growth(s30){
  if (s30 == null) return `<span class="g none"><span aria-hidden="true">—</span><span class="sr">no data</span></span>`;
  if (s30 > 0) return `<span class="g pos">+${k(s30)}</span>`;
  return `<span class="g flat">${s30 === 0 ? "+0" : "−" + k(-s30)}</span>`;
}
function drawPanel(s){
  const word = s.word, n = word ? (s.c.get(word) || 0) : 0;
  $("#kw").textContent = word || "—";
  drawChart(word);
  // what the pointer is on, in words: an observed total, or (over the projected days) a projected one
  const q = hov && ppts[hov - 1];
  $("#kw-count").textContent = q ? `Projected, not observed: about ${num(q.n)} questions in the ${span[win]} window ending ${fmt(q.t, true)}` +
      (band ? ` (nominal ${Math.round(P.level * 100)}% interval ${q.lo}–${q.hi})` : "")
    : word ? `${ppts.length ? "Observed: " : ""}${plural(n, "question")} in the ${label[win]} up to ${fmt(end, true)}` : "No questions in this window.";
  drawProjection(word);
  const L = D.leaders, hotList = kind === "areas" && L && L.areas_hot;
  const rows = L && word ? ((L[kind] || {})[word] || []).filter(([name]) => isRepo(name)) : [];
  $("#lead-title").textContent = hotList ? "Hottest in this area" : "Most-starred repos";
  $("#leaders").innerHTML = rows.length ? (allRepos ? rows : rows.slice(0, 5)).map(([name, stars, s30, desc]) =>
    `<li><div><a class="repo" href="https://github.com/${encodeURI(name)}" target="_blank" rel="noopener noreferrer">${esc(name)}</a>` +
    (desc ? `<span class="desc">${esc(desc)}</span>` : "") + `</div><span class="stars">★ ${k(stars)}</span>${growth(s30)}</li>`).join("")
    : `<li class="none">${L ? "No tracked repo matches this word." : "Star counts are not included in this build."}</li>`;
  const more = $("#more");
  more.hidden = rows.length <= 5;
  more.textContent = allRepos ? "Show fewer" : `Show all ${rows.length}`;
  more.setAttribute("aria-expanded", String(allRepos));
  $("#lead-foot").textContent = hotList ? "The corpus's hot list: ranked by stars gained in the last 30 days." + (L.as_of ? ` Stars as of ${L.as_of}.` : "")
    : L && L.as_of ? `Ranked by stars. Stars as of ${L.as_of}.` : "";
}
$("#more").onclick = () => { allRepos = !allRepos; drawPanel(now()); };

// the projection's controls, its two numbers and label, the notice and the method (all hidden while it is off)
// a label compares the projected window total with the latest observed one: a projected change, not a trend the method found
const LABEL = {"1": ["Rising", "projected above the latest observed total, which lies below the interval: a change from now, not a trend the method found"],
  "0": ["Stable", "the latest observed total lies inside the projected interval"],
  "-1": ["Falling", "projected below the latest observed total, which lies above the interval: a change from now, not a trend the method found"]};
function drawProjection(word){
  if (!P) return;
  const f = proj ? projOf(word) : null;
  $("#hor").hidden = !proj; $("#proj-sum").hidden = !proj; $("#proj-note").hidden = !proj;
  $("#legend").hidden = !ppts.length; $("#lg-band").hidden = !band;
  if (!proj) return;
  $("#proj-disc").textContent = P.sample ? "Illustrative forecast based on simulated question activity. Not a prediction of actual user demand."
    : "A statistical projection of the logged question counts, not a promise of future demand.";
  const sum = $("#proj-sum"), what = kind === "areas" ? "area" : "keyword";
  if (P.status !== "ok"){ sum.textContent = P.reason; $("#proj-method").innerHTML = method(null, null); return; }
  if (!word){ sum.textContent = "No keyword or area is followed in this window."; $("#proj-method").innerHTML = method(null, null); return; }
  if (!f){
    const have = ROWS.filter(r => r[0] > P.from && r[0] <= P.origin && r[IDX[kind]].includes(word)).length;
    sum.textContent = `No projection for ${word}: a ${what} needs at least ${plural(P.min_events, "question")} over ${P.min_days} observed days, ` +
      `and ${word} has ${have}. Too few to project.`;
    $("#proj-method").innerHTML = method(word, null); return;
  }
  const q = f.p[hor - 1], lvl = Math.round(P.level * 100);
  const range = band ? ` · nominal ${lvl}% interval <b>${q[1]}–${q[2]}</b>` : "";
  const label = band && q[3] != null ? `<span class="trend">${LABEL[String(q[3])][0]}</span> <span class="why">${LABEL[String(q[3])][1]}</span>`
    : `<span class="trend">No trend label</span> <span class="why">${P.intervals[kind] ? "" : `the backtest did not support an interval for ${what}s`}</span>`;
  sum.innerHTML = `<div class="r"><span class="k">Latest observed</span><span><b>${f.last}</b> ${f.last == 1 ? "question" : "questions"} in the ${span[win]} window to ${fmt(P.origin, true)}</span></div>` +
    `<div class="r"><span class="k">Projected</span><span>about <b>${num(q[0])}</b> in the ${span[win]} window to ${fmt(P.origin + hor * DAY, true)}${range}</span></div><div>${label}</div>`;
  $("#proj-method").innerHTML = method(word, f);
}
// the method and the data behind the numbers, from the page's own data (nothing is hard-coded here)
function method(word, f){
  const B = P.backtest || {}, lvl = Math.round(P.level * 100), hs = (P.horizons || []).join(" / ");
  const two = a => (a || []).map(v => v == null ? "–" : v.toFixed(2)).join(" / ");
  const out = [];
  out.push(`<p><b>What it projects.</b> The chart's rolling ${span[win]} total of questions ` +
    `${word ? (kind === "areas" ? "in the area " : "mentioning ") + `<b>${esc(word)}</b>` : "about a keyword or area"}, carried 1 to 7 days past the forecast origin, ` +
    `${fmtUTC(P.origin, true)}: the last question in the log. A window that still holds days before the origin keeps their observed counts; only the days after it are projected. ` +
    `Solid line: observed; dashed line: projected, never observed. With the projection off the chart is unchanged.</p>`);
  if (P.status === "ok"){
    const name = {naive: "repeating the last 24 hours", seasonal_naive: "the same day a week before", moving_average: "the mean of the last 7 days",
      ses: "simple exponential smoothing", holt_damped: "Holt's damped trend", mean: "the mean of all observed days"};
    const others = Object.keys(B.score || {}).filter(m => m !== P.method && m !== "naive" && m !== "mean")
      .map(m => `${name[m]} ${B.score[m].toFixed(2)}`).join(", ");
    const fit = f && f.fit && f.fit.alpha != null ? ` Its smoothing constant for ${esc(word)} is ${f.fit.alpha.toFixed(2)}, fitted to that history.` : "";
    const mine = B.mae[P.method], ref = B.mae.mean, n = (P.horizons || []).length;
    const lower = ref ? ref.filter((v, i) => v != null && mine[i] != null && v < mine[i]).length : 0;
    out.push(`<p><b>Method.</b> ${esc(P.label)} of the questions in each 24-hour period before the origin; the projection repeats its last level.${fit} ` +
      `In a rolling-origin backtest on this log (at every origin with at least ${P.min_days} observed days before it, each method saw only the days before, ` +
      `and its total for the next ${hs} days was compared with what followed; ${(B.terms || {}).keywords || 0} keywords and ${(B.terms || {}).areas || 0} areas, ` +
      `${(B.cases && B.cases.all || []).join(" / ")} cases), its mean absolute error was <b>${two(mine)}</b> questions, ` +
      `against ${two(B.mae.naive)} for ${name.naive}, the baseline. Score (error relative to the baseline, averaged over the three horizons; lower is better): ` +
      `${B.score[P.method].toFixed(2)}; ${others}.</p>`);
    if (B.score.mean != null) out.push(`<p><b>Why this method.</b> ` +
      (lower ? `The mean of all observed days had the lower error at ${lower === n ? "every horizon" : `${lower} of the ${n} horizons`} ` +
        `(${two(ref)} against ${two(mine)}; score ${B.score.mean.toFixed(2)})${P.sample ? ", because the simulator keeps most topics at a constant rate" : ""}. `
        : `The mean of all observed days scored ${B.score.mean.toFixed(2)}. `) +
      `It is not used because it cannot follow a change, which a projection of interest needs: a product decision, taken after the first backtest ` +
      `of the simulated log, not an empirical result. Among the methods that can follow a change, ${esc(P.label.toLowerCase())} had the lowest score.</p>`);
    const C = (B.coverage || {})[kind] || {}, held = (B.held || {})[kind] || {}, what = kind === "areas" ? "area" : "keyword";
    const all = Object.values(C).flat().filter(v => v != null), need = Math.round((P.min_coverage || 0) * 100);
    const failed = Object.keys(held).filter(k => !held[k]).map(k => span[k]);
    out.push(`<p><b>Uncertainty.</b> The band is a nominal ${lvl}% interval: a Poisson count around the projected days. It leaves out the error of the ` +
      `projection itself, so the backtest checked it for every window and day ahead the page shows: it held ` +
      `${all.length ? Math.round(Math.min(...all) * 100) + "–" + Math.round(Math.max(...all) * 100) + "%" : "an unknown share"} of the observed ${what} totals` +
      (P.intervals[kind] ? `, never below the ${need}% it needs, so it is shown.`
        : `, below the ${need}% it needs in the ${failed.join(" and ") || "some"} ${failed.length > 1 ? "windows" : "window"}, so ${kind} get no band and no label.`) +
      ` The method was chosen and the band checked on this same ${P.sample ? "simulated " : ""}log: there is no separate test set.</p>`);
    out.push(`<p><b>Labels.</b> A label compares the projected window total with the latest observed one: rising when the latest total lies below the interval, ` +
      `falling when it lies above, stable inside it. ${esc(P.label)} projects a flat level, so a label is a projected change from the latest total ` +
      `(observed days leave the window and projected ones take their place), not a trend the method found.</p>`);
  }
  const from = fmtUTC(P.from, true);
  out.push(`<p><b>Data.</b> ${P.observed} complete 24-hour periods of ${P.sample ? "simulated questions (a made-up log, not visitors)" : "logged questions"}, ` +
    `${from} to ${fmtUTC(P.origin, true)}. ${kind === "areas" ? "An area" : "A keyword"} is projected only with at least ${P.min_days} observed days and ` +
    `${plural(P.min_events, "question")}; a period the log did not cover is left out, never counted as zero` +
    `${P.sample ? " (every period here lies inside the simulator's own window, so a period nobody asked about is a genuine zero)" : ""}. ` +
    `No model is called and no repository metric is an input${P.sample ? " (the repository metrics on this page are real)" : ""}; ` +
    `the numbers were computed when this page was written.</p>`);
  return out.join("");
}
if (P){
  $("#proj-bar").hidden = false;
  $("#lg-band").lastChild.textContent = `Nominal ${Math.round(P.level * 100)}% interval`;
  $("#proj").onclick = () => { proj = !proj; hov = 0; $("#proj").setAttribute("aria-checked", String(proj)); draw(); };
  document.querySelectorAll("#hor button").forEach(b => b.onclick = () => {
    document.querySelectorAll("#hor button").forEach(o => o.setAttribute("aria-pressed", String(o === b))); hor = +b.dataset.v; hov = 0; draw(); });
}

function drawPosts(){
  const ps = topN(count(slice(end, win), 3), 5);
  $("#posts").innerHTML = ps.length ? ps.map(([i, n]) => { const [title, url] = D.posts[i];
    return `<li>${isUrl(url) ? `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(title)}</a>` : esc(title)}<span class="n">${n}&times;</span></li>`; }).join("")
    : `<li class="none">No posts cited in this window.</li>`;
}

function tip(ev, html){ const t = $("#tip"); if (!ev){ t.style.opacity = 0; return; }
  t.innerHTML = html; t.style.left = (ev.clientX + 12) + "px"; t.style.top = (ev.clientY + 12) + "px"; t.style.opacity = 1; }
function seg(id, set){ document.querySelectorAll(`#${id} button`).forEach(b => b.onclick = () => {
  document.querySelectorAll(`#${id} button`).forEach(o => o.setAttribute("aria-pressed", o === b)); set(b.dataset.v); draw(); }); }
seg("view", v => { view = v; $("#asked-box").hidden = v !== "ranked"; $("#cloud-box").hidden = v !== "cloud"; });
seg("kind", v => { kind = v; sel = null; allRepos = false; hov = 0; }); seg("win", v => { win = +v; allRepos = false; hov = 0; });
function draw(){
  if (!ROWS.length){ $("#asked").innerHTML = '<li class="none">No questions yet.</li>'; return; }
  const s = now();
  $("#when").textContent = `${label[win]}, up to ${fmt(end, true)} · ${plural(slice(end, win).length, "question")}`;
  drawRanked(s); if (view === "cloud") drawCloud(s); drawPanel(s); drawPosts();
}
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


SAMPLE_END = datetime(2026, 12, 13, 18, tzinfo=timezone.utc)


def sample(days: int = 30, seed: int = 0, end: datetime | None = None,
           areas: dict[str, list[str]] | None = None) -> list[dict]:
    """A made-up log in Cloud Logging export form, over the corpus's areas. Popularity falls off with an area's
    (random) rank; MCP questions grow through the period and world-model questions jump in the last week and
    are often refused, so the trend and gap parts have something to find. The keywords come from an area's
    GitHub topics through the agent's own extraction (agent/demand_fields.py); post titles say they are samples.
    The simulator's window is [end - days, end) (end: SAMPLE_END by default), with 14 to 24 questions on each of
    its days: no pause, so inside it a topic nobody asked about is a genuine zero."""
    rng = random.Random(seed)
    areas = areas or sample_areas()
    end = end or SAMPLE_END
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
    r.add_argument("--projection", action="store_true",
                   help="add a projection of question counts to the page (statistics only: training/forecast.py)")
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
        args.html.write_text(page(page_data(all_entries, db=args.db, hot=args.hot, projection=args.projection)),
                             encoding="utf-8")
        print(f"\nwrote {args.html}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
