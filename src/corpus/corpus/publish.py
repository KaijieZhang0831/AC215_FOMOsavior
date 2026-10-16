"""Publish everything readers need as plain files, so nothing ever reads the live database.

Written by the daemon after rank, at the start / every 15 min / end of a fetch, and after postcheck:
  data/dashboard.json   every number, list and chart the dashboard shows, precomputed
  data/hot.json         today's hot list per area
  data/docs.jsonl       every current document, one per line (what the RAG layer and corpus.api read)
Space for time: readers open a file and render; the database stays single-writer and locked.
"""
from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path

log = logging.getLogger("corpus.publish")
RUNS_SHOWN = 50


def _rows(con, sql, *params) -> list[dict]:
    cur = con.execute(sql, list(params))
    cols = [c[0] for c in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def _atomic_write(path: Path, write) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        write(f)
    os.replace(tmp, path)


def publish(con, data_dir: Path | str) -> dict:
    data_dir = Path(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.monotonic()

    hot_rows = _rows(con, "SELECT area, rank, repo_name, stars, stars_30d, burst, language, description, first_seen "
                          "FROM area_member WHERE status IN ('hot','seed') ORDER BY area, rank NULLS LAST")
    hot: dict[str, list] = {}
    for r in hot_rows:
        hot.setdefault(r.pop("area"), []).append(r)

    m = _rows(con, """SELECT (SELECT count(*) FROM area_member WHERE status IN ('hot','seed')) hot,
                             (SELECT count(*) FROM area_member WHERE status = 'retained') retained,
                             (SELECT count(DISTINCT area) FROM area_member) areas,
                             (SELECT count(*) FROM doc WHERE valid_to IS NULL) docs,
                             (SELECT count(DISTINCT repo_id) FROM doc WHERE valid_to IS NULL) repos_with_docs,
                             (SELECT count(DISTINCT repo_name) FROM area_member) tracked,
                             (SELECT max(finished_at) FROM ingest_run) last_run""")[0]
    dash = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "metrics": m,
        "hot": hot,
        "area_velocity": _rows(con, "SELECT area, count(*) n, sum(stars_30d) s30 FROM area_member WHERE status IN ('hot','seed') GROUP BY 1 ORDER BY 1"),
        "docs_by_type": _rows(con, "SELECT doc_type, count(*) n FROM doc WHERE valid_to IS NULL GROUP BY 1 ORDER BY 1"),
        "docs_by_area": _rows(con, "SELECT domain AS area, count(*) n FROM doc WHERE valid_to IS NULL GROUP BY 1 ORDER BY 1"),
        "length_buckets": _rows(con, """SELECT CASE WHEN n_chars < 1000 THEN 'a <1k' WHEN n_chars < 5000 THEN 'b 1-5k'
                                        WHEN n_chars < 20000 THEN 'c 5-20k' ELSE 'd >20k' END bucket, count(*) n
                                        FROM doc WHERE valid_to IS NULL GROUP BY 1 ORDER BY 1"""),
        "age_by_month": _rows(con, """SELECT strftime(date_trunc('month', event_time), '%Y-%m') AS period, count(*) n FROM doc
                                      WHERE valid_to IS NULL AND event_time >= now() - INTERVAL 24 MONTH GROUP BY 1 ORDER BY 1"""),
        "gaps": _rows(con, """SELECT r.repo_name, t.doc_type FROM (SELECT DISTINCT repo_id, repo_name FROM doc WHERE valid_to IS NULL) r
                              CROSS JOIN (SELECT DISTINCT doc_type FROM doc WHERE valid_to IS NULL) t
                              LEFT JOIN (SELECT repo_id, doc_type FROM doc WHERE valid_to IS NULL GROUP BY 1, 2) c USING (repo_id, doc_type)
                              WHERE c.repo_id IS NULL ORDER BY 1, 2"""),
        "docs_per_day": _rows(con, "SELECT strftime(valid_from, '%Y-%m-%d') AS date, count(*) n FROM doc GROUP BY 1 ORDER BY 1"),
        "runs": _rows(con, f"""SELECT kind, started_at, finished_at, repos_visited, api_calls, quota_used, n_docs_new, n_docs_changed,
                               n_docs_unchanged, error FROM ingest_run ORDER BY started_at DESC LIMIT {RUNS_SHOWN}"""),
        "due": _rows(con, """SELECT source, count(*) FILTER (WHERE next_due_at <= now()) due_now,
                             count(*) FILTER (WHERE next_due_at > now()) waiting, min(next_due_at) AS next_due
                             FROM source_cursor WHERE source != 'gh_repo' GROUP BY 1 ORDER BY 1"""),
        "checks": _rows(con, """SELECT phase, name, ok, severity, detail, checked_at FROM health_check h
                                WHERE checked_at = (SELECT max(checked_at) FROM health_check WHERE phase = h.phase)
                                ORDER BY ok, severity, name"""),
        "versions": _rows(con, "SELECT doc_type, count(DISTINCT doc_id) docs, count(*) - count(DISTINCT doc_id) extra_versions FROM doc GROUP BY 1"),
    }
    _atomic_write(data_dir / "dashboard.json", lambda f: json.dump(dash, f, ensure_ascii=False, default=str))
    _atomic_write(data_dir / "hot.json", lambda f: json.dump({"generated_at": dash["generated_at"], "hot": hot}, f, ensure_ascii=False, default=str))

    def write_docs(f):
        cur = con.execute("SELECT * FROM doc WHERE valid_to IS NULL ORDER BY domain, repo_name, doc_type, doc_id")
        cols = [c[0] for c in cur.description]
        while True:
            rows = cur.fetchmany(2000)
            if not rows:
                break
            for row in rows:
                rec = dict(zip(cols, row))
                rec["meta"] = json.loads(rec["meta"]) if rec.get("meta") else {}
                f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
    _atomic_write(data_dir / "docs.jsonl", write_docs)
    log.info("published dashboard.json, hot.json, docs.jsonl (%d docs) in %.1f s", m["docs"], time.monotonic() - t0)
    return dash
