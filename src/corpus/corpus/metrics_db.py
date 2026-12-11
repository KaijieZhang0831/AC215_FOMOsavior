"""Export the metrics database the agent queries (data/fomo.duckdb) from the corpus's own tables.

No new collection: everything comes from what the corpus already stores.

  repo_meta / repo_aliases   <- source_cursor (gh_repo state: id, name, area, language)
  repo_snapshots             <- every cached GraphQL state check in raw_fetch (stars, archived, pushed_at per fetch)
  repo_events (releases)     <- release-note documents (one ReleaseEvent per release, last `days` days)
  hn_stories                 <- hn_story documents (points, comments, posted time)
  repo_trend                 <- area_member (today's rank, stars_30d, burst, language, description per area)
  export_meta                <- the corpus data_version this export was built from

The file is written to a temporary path and swapped in atomically, so a running agent-api that
opens it read-only between requests never sees a half-written database. Schema: metrics_schema.sql.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
from datetime import datetime, timedelta
from importlib import resources
from pathlib import Path

import duckdb

from .client import parse_ts, utcnow
from .versioning import current_version

log = logging.getLogger("corpus.metrics_db")
SCHEMA = resources.files("corpus").joinpath("metrics_schema.sql").read_text()


def _json(v):
    return json.loads(v) if isinstance(v, str) else (v or {})


def _story_id(doc_id: str) -> int:
    tail = doc_id.rsplit(":", 1)[-1]
    return int(tail) if tail.isdigit() else int(hashlib.sha1(doc_id.encode()).hexdigest()[:12], 16)


def build(con: duckdb.DuckDBPyConnection, out_path: Path | str, now: datetime | None = None,
          days: int = 365) -> dict:
    """Build the metrics database at out_path from the corpus connection `con`. Returns row counts."""
    now = now or utcnow()
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".tmp")
    if tmp.exists():
        tmp.unlink()
    m = duckdb.connect(str(tmp))
    m.execute(SCHEMA)
    m.execute("BEGIN")          # one transaction: per-statement commits cost a WAL fsync each (minutes for 100k rows)
    counts = {"repos": 0, "snapshots": 0, "releases": 0, "hn_stories": 0, "trends": 0}

    # repo_meta from the latest state of every tracked repo
    states: dict[int, dict] = {}
    for _scope, cur, last_run in con.execute(
            "SELECT scope_id, cursor, last_run_at FROM source_cursor WHERE source = 'gh_repo' AND cursor IS NOT NULL").fetchall():
        st = _json(cur).get("state") or {}
        if st.get("repo_id") and st.get("repo_name"):
            st["_last_run"] = last_run
            states[int(st["repo_id"])] = st
    members: dict[str, list] = {}
    for r in con.execute("SELECT repo_name, area, status, rank, stars, stars_30d, burst, first_seen, updated_at, "
                         "language, description FROM area_member ORDER BY area").fetchall():
        members.setdefault(r[0].lower(), []).append(r)
    meta_rows, alias_rows, snap_rows = [], [], []
    for rid, st in states.items():
        mem = members.get(st["repo_name"].lower(), [])
        domain = st.get("domain") or (mem[0][1] if mem else "unknown")
        meta_rows.append((rid, st["repo_name"], domain, st.get("language"), None, mem[0][7] if mem else now))
        alias_rows.append((st["repo_name"].lower(), rid))
        if st.get("stars") is not None and st.get("_last_run"):
            snap_rows.append((rid, st["_last_run"], st.get("stars"), None, None, bool(st.get("archived")), parse_ts(st.get("pushed_at"))))
        counts["repos"] += 1
    if meta_rows:
        m.executemany("INSERT INTO repo_meta VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING", meta_rows)
        m.executemany("INSERT INTO repo_aliases VALUES (?, ?) ON CONFLICT DO NOTHING", alias_rows)

    # one snapshot per repo per cached state check
    for fetched_at, payload in con.execute(
            "SELECT fetched_at, payload FROM raw_fetch WHERE source = 'github' AND source_url LIKE '%/graphql' "
            "ORDER BY fetched_at").fetchall():
        data = _json(payload).get("data") or {}
        for node in data.values():
            if not isinstance(node, dict) or node.get("databaseId") not in states:
                continue
            snap_rows.append((node["databaseId"], fetched_at, node.get("stargazerCount"), node.get("forkCount"), None,
                              bool(node.get("isArchived")), parse_ts(node.get("pushedAt"))))
            counts["snapshots"] += 1
    if snap_rows:
        m.executemany("INSERT INTO repo_snapshots VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING", snap_rows)

    # releases -> ReleaseEvent rows
    rows = con.execute("SELECT doc_id, repo_id, event_time FROM doc WHERE doc_type = 'release_note' AND valid_to IS NULL "
                       "AND event_time >= ? AND repo_id IS NOT NULL", [now - timedelta(days=days)]).fetchall()
    rows = [(d, rid, "ReleaseEvent", "published", None, t) for d, rid, t in rows if rid in states and t is not None]
    if rows:
        m.executemany("INSERT INTO repo_events VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING", rows)
    counts["releases"] = len(rows)

    # HN stories
    hn_rows = []
    for doc_id, rid, title, url, meta, t, vf in con.execute(
            "SELECT doc_id, repo_id, title, source_url, meta, event_time, valid_from FROM doc "
            "WHERE doc_type = 'hn_story' AND valid_to IS NULL AND repo_id IS NOT NULL").fetchall():
        if rid not in states:
            continue
        mt = _json(meta)
        hn_rows.append((_story_id(doc_id), rid, title, mt.get("link_url") or url, mt.get("points"), mt.get("num_comments"), t, vf))
        counts["hn_stories"] += 1
    if hn_rows:
        m.executemany("INSERT INTO hn_stories VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING", hn_rows)

    # today's hot-list positions
    alias = {st["repo_name"].lower(): rid for rid, st in states.items()}
    trend_rows = []
    for name, rows_ in members.items():
        rid = alias.get(name)
        if rid is None:
            continue
        for (_n, area, status, rank, stars, s30, burst, _fs, upd, lang, desc) in rows_:
            trend_rows.append((rid, area, status, rank, stars, s30, burst, lang, desc, upd))
            counts["trends"] += 1
    if trend_rows:
        m.executemany("INSERT INTO repo_trend VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING", trend_rows)

    m.execute("INSERT INTO export_meta VALUES (?, ?, ?)",
              [now, current_version(con), "exported by corpus metrics_db.build from corpus.duckdb"])
    m.execute("COMMIT")
    m.close()
    os.replace(tmp, out)
    log.info("metrics db %s: %s", out, counts)
    return counts
