"""Publish everything readers need as plain files, so nothing ever reads the live database.

Written after every stage and every 15 min during a long fetch:
  data/docs/<YYYY-MM-DD>.jsonl.gz   the day's ledger: every document version first observed that day, plus a
                                    tombstone for every version closed that day. A day's file never changes once
                                    the day is over, so DVC stores each day once (the archive grows by the day's
                                    changes only). Current state = latest event per doc_id across all days.
  data/docs.manifest.json           data version, per-day file hashes and row counts, contract failures
  data/docs.jsonl                   convenience: the current state in one file (not DVC-tracked, rebuilt each publish)
  data/hot.json                     today's hot list per area
  data/dashboard.json               every number, list and chart the dashboard shows, precomputed
All carry the dataset version (versioning.py). Space for time: readers open a file and render.
"""
from __future__ import annotations

import gzip
import hashlib
import io
import json
import logging
import os
import time
from pathlib import Path

from .contract import validate
from .versioning import current_version, file_sha256

log = logging.getLogger("corpus.publish")
RUNS_SHOWN = 50
DOC_COLS = ["doc_id", "doc_type", "source", "source_url", "repo_id", "repo_name", "domain", "title", "text", "lang", "n_chars",
            "event_time", "valid_from", "valid_to", "content_hash", "fetch_id", "meta"]


def _rows(con, sql, *params) -> list[dict]:
    cur = con.execute(sql, list(params))
    cols = [c[0] for c in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def _atomic_write(path: Path, write) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        write(f)
    os.replace(tmp, path)


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def _record(rec: dict) -> dict:
    rec = dict(rec)
    rec["meta"] = json.loads(rec["meta"]) if isinstance(rec.get("meta"), str) and rec["meta"] else (rec.get("meta") or {})
    return rec


def _day_ledger(con, day: str) -> tuple[list[str], int, list[str]]:
    """Lines of one day's file: version rows (valid_from on that day) and tombstones (valid_to on that day).
    Deterministic order so unchanged content gives identical bytes. Returns (lines, invalid count, examples)."""
    lines, invalid, examples = [], 0, []
    cur = con.execute(f"SELECT {', '.join(DOC_COLS)} FROM doc WHERE CAST(valid_from AS DATE) = CAST(? AS DATE) ORDER BY doc_id, valid_from", [day])
    cols = [c[0] for c in cur.description]
    for row in cur.fetchall():
        rec = _record(dict(zip(cols, row)))
        check = {**rec, "valid_to": None}          # the contract is about the content, not about later supersession
        why = validate(check)
        if why:
            invalid += 1
            if len(examples) < 5:
                examples.append(f"{rec['doc_id']}: {why}")
            continue
        rec.pop("valid_to", None)                   # a ledger row is an observation; closure is its own event below
        lines.append(json.dumps(rec, ensure_ascii=False, default=str, sort_keys=True))
    for doc_id, valid_from, valid_to in con.execute(
            "SELECT doc_id, valid_from, valid_to FROM doc WHERE valid_to IS NOT NULL AND CAST(valid_to AS DATE) = CAST(? AS DATE) "
            "ORDER BY doc_id, valid_to", [day]).fetchall():
        # a tombstone names the exact version it closes, so it can never remove a replacement written at the same instant
        lines.append(json.dumps({"doc_id": doc_id, "tombstone": True, "closes": str(valid_from), "at": str(valid_to)}, sort_keys=True))
    return lines, invalid, examples


def _gz(lines: list[str]) -> bytes:
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0) as g:   # mtime 0: identical content -> identical bytes -> same DVC hash
        for ln in lines:
            g.write((ln + "\n").encode("utf-8"))
    return buf.getvalue()


def publish_ledger(con, data_dir: Path, old_manifest: dict) -> tuple[dict, int, list[str]]:
    """Write/refresh data/docs/<day>.jsonl.gz for every day present in `doc`. Days whose row counts and
    latest timestamps match the previous manifest are skipped (their file cannot have changed)."""
    ddir = data_dir / "docs"
    ddir.mkdir(parents=True, exist_ok=True)
    days = _rows(con, """SELECT day, count(*) AS n, max(ts) AS last FROM (
                           SELECT CAST(valid_from AS DATE) AS day, valid_from AS ts FROM doc
                           UNION ALL SELECT CAST(valid_to AS DATE), valid_to FROM doc WHERE valid_to IS NOT NULL)
                         GROUP BY 1 ORDER BY 1""")
    files, invalid_total, examples = {}, 0, []
    old_files = (old_manifest or {}).get("files", {})
    for d in days:
        day = str(d["day"])
        key = f"{d['n']}|{d['last']}"
        prev = old_files.get(day)
        path = ddir / f"{day}.jsonl.gz"
        if prev and prev.get("key") == key and path.exists():
            files[day] = prev
            invalid_total += prev.get("contract_invalid", 0)
            continue
        lines, invalid, ex = _day_ledger(con, day)
        data = _gz(lines)
        _atomic_write_bytes(path, data)
        files[day] = {"key": key, "n_rows": len(lines), "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
                      "contract_invalid": invalid}
        invalid_total += invalid
        examples += ex
    return files, invalid_total, examples


def publish(con, data_dir: Path | str) -> dict:
    data_dir = Path(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.monotonic()
    version = current_version(con)
    generated_at = time.strftime("%Y-%m-%d %H:%M:%S")
    mpath = data_dir / "docs.manifest.json"
    old_manifest = json.loads(mpath.read_text(encoding="utf-8")) if mpath.exists() else {}

    hot_rows = _rows(con, "SELECT area, rank, repo_name, stars, stars_30d, burst, language, description, first_seen "
                          "FROM area_member WHERE status IN ('hot','seed') ORDER BY area, stars_30d DESC NULLS LAST, rank NULLS LAST")
    hot: dict[str, list] = {}
    for r in hot_rows:
        hot.setdefault(r.pop("area"), []).append(r)

    # ---- the daily ledger (what DVC tracks) ----
    files, n_bad, bad_examples = publish_ledger(con, data_dir, old_manifest)
    for b in bad_examples:
        log.warning("contract: %s", b)

    # ---- current state in one file (convenience, not DVC-tracked) ----
    n_ok = 0

    def write_docs(f):
        nonlocal n_ok
        cur = con.execute(f"SELECT {', '.join(DOC_COLS)} FROM doc WHERE valid_to IS NULL ORDER BY domain, repo_name, doc_type, doc_id")
        cols = [c[0] for c in cur.description]
        while True:
            rows = cur.fetchmany(2000)
            if not rows:
                break
            for row in rows:
                rec = _record(dict(zip(cols, row)))
                if validate(rec):
                    continue
                f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
                n_ok += 1
    _atomic_write(data_dir / "docs.jsonl", write_docs)

    m = _rows(con, """SELECT (SELECT count(*) FROM area_member WHERE status IN ('hot','seed')) hot,
                             (SELECT count(*) FROM area_member WHERE status = 'retained') retained,
                             (SELECT count(DISTINCT area) FROM area_member) areas,
                             (SELECT count(*) FROM doc WHERE valid_to IS NULL) docs,
                             (SELECT count(DISTINCT repo_id) FROM doc WHERE valid_to IS NULL) repos_with_docs,
                             (SELECT count(DISTINCT repo_name) FROM area_member) tracked,
                             (SELECT max(finished_at) FROM ingest_run) last_run""")[0]
    m["data_version"] = version
    m["contract_invalid"] = n_bad
    manifest = {"data_version": version, "generated_at": generated_at, "n_docs": n_ok, "contract_invalid": n_bad,
                "layout": "data/docs/<day>.jsonl.gz = versions first observed that day + tombstones; current = latest event per doc_id",
                "files": files, "docs_jsonl_sha256": file_sha256(data_dir / "docs.jsonl")}
    _atomic_write(mpath, lambda f: json.dump(manifest, f, indent=1, sort_keys=True))

    dash = {
        "generated_at": generated_at,
        "data_version": version,
        "metrics": m,
        "hot": hot,
        "ledger": [{"day": d, **{k: v for k, v in info.items() if k != "key"}} for d, info in sorted(files.items())],
        "pipeline_metrics": _rows(con, """SELECT name, value, target, ok, severity FROM metric
                                          WHERE measured_at = (SELECT max(measured_at) FROM metric) ORDER BY ok NULLS LAST, name"""),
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
                               n_docs_unchanged, data_version, error FROM ingest_run ORDER BY started_at DESC LIMIT {RUNS_SHOWN}"""),
        "due": _rows(con, """SELECT source, count(*) FILTER (WHERE next_due_at <= now()) due_now,
                             count(*) FILTER (WHERE next_due_at > now()) waiting, min(next_due_at) AS next_due
                             FROM source_cursor WHERE source != 'gh_repo' GROUP BY 1 ORDER BY 1"""),
        "checks": _rows(con, """SELECT phase, name, ok, severity, detail, checked_at FROM health_check h
                                WHERE checked_at = (SELECT max(checked_at) FROM health_check WHERE phase = h.phase)
                                ORDER BY ok, severity, name"""),
        "versions": _rows(con, "SELECT doc_type, count(DISTINCT doc_id) docs, count(*) - count(DISTINCT doc_id) extra_versions FROM doc GROUP BY 1"),
    }
    _atomic_write(data_dir / "dashboard.json", lambda f: json.dump(dash, f, ensure_ascii=False, default=str))
    _atomic_write(data_dir / "hot.json", lambda f: json.dump({"generated_at": generated_at, "data_version": version, "hot": hot},
                                                              f, ensure_ascii=False, default=str))
    log.info("published ledger (%d day files), docs.jsonl (%d current docs, %d failed the contract), hot.json, dashboard.json; "
             "data version %s; %.1f s", len(files), n_ok, n_bad, version, time.monotonic() - t0)
    return dash
