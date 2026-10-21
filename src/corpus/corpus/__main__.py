"""Corpus CLI. One command per pipeline stage, plus the unattended loop.

  python -m corpus select                    stage 1: which projects each area follows today (daily)
  python -m corpus ingest [--all]            stage 2: fetch README / release notes / HN for every tracked project that is due
  python -m corpus process                   stage 3: re-apply cleaning rules, validate the contract, metrics + drift, stamp a data version
  python -m corpus publish                   stage 4: write docs.jsonl, hot.json, dashboard.json (+ docs.manifest.json)
  python -m corpus daemon                    the unattended loop: preflight -> select -> ingest -> process -> postcheck -> publish, daily
  python -m corpus check                     run the built-in checks now (--preflight / --post)
  python -m corpus selftest [--repo o/n]     live smoke test: one real project into a temp DB, verify, delete
  python -m corpus metrics                   print the latest metrics
  python -m corpus snapshot                  print the current data version and the DVC commands to pin it
  python -m corpus pin                       run them: dvc add + push, git commit + tag corpus_<version> (daemon does this with CORPUS_DVC=1)
  python -m corpus status                    hot lists, counts, last runs, coverage gaps
  python -m corpus export --out docs.jsonl   current documents as JSONL (--since for increments)
  python -m corpus export-metrics            rebuild data/fomo.duckdb, the metrics views the agent queries (publish does this too)
  python -m corpus export-areas --out f.yaml tracked projects per area in domains.yaml format (for the collector)
  (rank = select, run = ingest, kept as aliases)

Logs go to stdout and to <data dir>/logs/corpus.log (rotated, 10 MB x 5).
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
import uuid
from logging.handlers import RotatingFileHandler

import yaml

from . import db
from . import metrics as metrics_mod
from . import metrics_db
from .checks import postcheck, preflight, record
from .client import BudgetExhausted, Client, utcnow
from .config import load_areas
from .pipeline import SOURCES, run_all
from .publish import publish
from .rank import members, rank_areas
from .selftest import selftest
from .stages import process
from .store import Counts
from .versioning import compute_version, current_version, dvc_hint, pin_with_dvc

log = logging.getLogger("corpus")
RANK_MIN_GAP_H = 20          # a restarted daemon must not re-select (and re-spend points) within the same day
PUBLISH_EVERY_S = 900        # during a long fetch, republish the readers' files every 15 min


def setup_logging() -> None:
    if logging.getLogger().handlers:
        return
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    root.addHandler(sh)
    log_dir = os.environ.get("FOMO_CORPUS_LOG_DIR") or os.path.join(os.path.dirname(str(db.DB_PATH)) or ".", "logs")
    try:
        os.makedirs(log_dir, exist_ok=True)
        fh = RotatingFileHandler(os.path.join(log_dir, "corpus.log"), maxBytes=10_000_000, backupCount=5, encoding="utf-8")
        fh.setFormatter(fmt)
        root.addHandler(fh)
    except OSError as e:  # read-only mount etc.: stdout only
        log.warning("file logging disabled: %r", e)


def _log_run(con, run_id, kind, started, visited, client, total, error, data_version=None):
    con.execute(
        "INSERT INTO ingest_run (run_id, kind, started_at, finished_at, repos_visited, api_calls, quota_used, "
        "n_docs_new, n_docs_changed, n_docs_unchanged, error, data_version) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [run_id, kind, started, utcnow(), visited, client.calls if client else 0, client.quota_used if client else 0,
         total["new"], total["changed"], total["unchanged"], error, data_version or current_version(con)])


def _publish(con) -> None:
    try:
        publish(con, db.DB_PATH.parent)
    except Exception as e:  # noqa: BLE001 - readers keep the previous files
        log.warning("publish failed: %r", e)
    _export_metrics(con)


def _export_metrics(con) -> None:
    """data/fomo.duckdb, the metrics database the agent queries, rebuilt from the corpus tables."""
    try:
        counts = metrics_db.build(con, db.DB_PATH.parent / "fomo.duckdb")
        log.info("metrics db: %s", counts)
    except Exception as e:  # noqa: BLE001 - the previous export stays in place
        log.warning("metrics export failed: %r", e)


def _budget(args, env, default) -> int:
    return int(getattr(args, "budget", None) or os.environ.get(env, default))


# ---------- stages ----------

def cmd_select(args, con=None) -> int:
    own = con is None
    con = con or db.connect()
    areas = load_areas()
    if getattr(args, "areas", None):
        wanted = set(args.areas.split(","))
        areas = [a for a in areas if a.name in wanted]
    run_id, started = uuid.uuid4().hex[:12], utcnow()
    client = Client(con, budget=_budget(args, "CORPUS_RANK_BUDGET", 3500), keep_raw=False)
    error, summary = None, {}
    log.info("select %s: %d areas, top %d each, pool %d", run_id, len(areas), args.top, args.pool)
    try:
        summary = rank_areas(con, client, areas, utcnow(), top_n=args.top, pool=args.pool, log=log.info)
    except BudgetExhausted as e:
        error = str(e)
        log.warning("select stopped: %s", e)
    _log_run(con, run_id, "select", started, sum(summary.values()), client, Counts(), error)
    _publish(con)
    log.info("select done: %d projects tracked, %d requests (%d points), waited %.0f s for rate limits",
             len(members(con, areas)), client.calls, client.quota_used, client.waited_s)
    if own:
        con.close()
    return 0


def cmd_ingest(args, con=None) -> int:
    own = con is None
    con = con or db.connect()
    areas = load_areas()
    names = members(con, areas)
    if not names:
        log.error("no tracked projects yet: run `corpus select` first")
        if own:
            con.close()
        return 1
    sources = tuple(s for s in args.source.split(",") if s) if args.source else tuple(SOURCES)
    run_id, started = uuid.uuid4().hex[:12], utcnow()
    client = Client(con, budget=_budget(args, "CORPUS_RUN_BUDGET", 4000), keep_raw=not args.no_raw)
    total, visited, error = Counts(), 0, None
    log.info("ingest %s: %d projects, sources %s, budget %d", run_id, len(names), ",".join(sources), client.budget)
    _publish(con)
    last_pub = time.monotonic()

    def progress(_n):
        nonlocal last_pub
        if time.monotonic() - last_pub > PUBLISH_EVERY_S:
            _publish(con)
            last_pub = time.monotonic()

    try:
        total, visited = run_all(con, client, names, utcnow(), sources, args.all, log=log.info, on_progress=progress)
    except BudgetExhausted as e:
        error = str(e)
        log.warning("ingest stopped: %s (cursors keep the progress; the next cycle continues)", e)
    _log_run(con, run_id, "ingest", started, visited, client, total, error)
    _publish(con)
    log.info("ingest done: %d projects, %d requests (%d points), docs +%d ~%d =%d, rate limit left %s, waited %.0f s",
             visited, client.calls, client.quota_used, total["new"], total["changed"], total["unchanged"],
             client.rate_limit_left, client.waited_s)
    if own:
        con.close()
    return 0


def cmd_process(args, con=None) -> int:
    own = con is None
    con = con or db.connect()
    run_id, started = uuid.uuid4().hex[:12], utcnow()
    log.info("process %s", run_id)
    res = process(con, run_id, db.DB_PATH.parent)
    counts = Counts()
    counts["changed"], counts["unchanged"] = res["changed"], res["unchanged"]
    _log_run(con, run_id, "process", started, 0, None, counts, None, res["version"])
    bad = [m for m in res["metrics"] if m.ok is False and m.severity == "error"]
    if own:
        con.close()
    return 1 if bad or res["contract_invalid"] else 0


def cmd_publish(args, con=None) -> int:
    own = con is None
    con = con or db.connect()
    run_id, started = uuid.uuid4().hex[:12], utcnow()
    publish(con, db.DB_PATH.parent)
    _export_metrics(con)
    _log_run(con, run_id, "publish", started, 0, None, Counts(), None)
    if own:
        con.close()
    return 0


# ---------- loop ----------

def _last_select_age_h(con) -> float | None:
    row = con.execute("SELECT max(finished_at) FROM ingest_run WHERE kind IN ('select', 'rank') AND error IS NULL").fetchone()
    return None if not row or row[0] is None else (utcnow() - row[0]).total_seconds() / 3600


def cycle(args) -> bool:
    """One unattended cycle. Returns True when every error-severity check passed."""
    con = db.connect()
    run_id = "cycle-" + uuid.uuid4().hex[:8]
    try:
        areas = load_areas()
        client = Client(con, budget=10, keep_raw=False)
        if not record(con, run_id, preflight(con, client, areas, db.DB_PATH), "preflight"):
            log.error("preflight failed; skipping this cycle")
            return False
        age = _last_select_age_h(con)
        if args.force_rank or age is None or age >= RANK_MIN_GAP_H:
            cmd_select(args, con)
        else:
            log.info("select skipped: last successful select %.1f h ago", age)
        cmd_ingest(args, con)
        cmd_process(args, con)
        ok = record(con, run_id, postcheck(con, top_n=args.top), "postcheck")
        _publish(con)
        _pin(con)
        return ok
    finally:
        con.close()


def _pin(con) -> None:
    """End of a cycle: pin the published files with DVC + git when CORPUS_DVC=1 (every cycle = one dataset version)."""
    if os.environ.get("CORPUS_DVC", "0") != "1":
        return
    version = current_version(con)
    if not version:
        return
    repo_root = os.environ.get("CORPUS_REPO", str(db.DB_PATH.parent.parent))
    res = pin_with_dvc(repo_root, version, git_push=os.environ.get("CORPUS_DVC_GIT_PUSH", "0") == "1")
    (log.info if res["status"] == "ok" else log.warning)("dvc pin %s: %s", res["status"], res["detail"])


def cmd_pin(args) -> int:
    con = db.connect()
    version = current_version(con)
    con.close()
    if not version:
        print("no data version yet: run `corpus process` first")
        return 1
    res = pin_with_dvc(args.repo, version, push_data=not args.no_push, git_push=args.git_push)
    print(f"{res['status']}: {res['detail']}")
    return 0 if res["status"] != "failed" else 1


def cmd_daemon(args) -> int:
    """preflight -> select -> ingest -> process -> postcheck -> publish, then sleep until the next cycle. Forever."""
    interval = float(args.interval_hours) * 3600
    runs = 0
    while True:
        started = time.monotonic()
        try:
            ok = cycle(args)
            log.info("cycle %d finished in %.0f s, checks %s", runs + 1, time.monotonic() - started, "ok" if ok else "with failures")
        except Exception as e:  # noqa: BLE001 - a failed cycle must not kill the loop
            log.exception("cycle failed: %r", e)
        runs += 1
        if args.max_runs and runs >= args.max_runs:
            return 0
        wait = max(interval - (time.monotonic() - started), 60)
        log.info("next cycle in %.1f h", wait / 3600)
        time.sleep(wait)


# ---------- inspection ----------

def cmd_check(args) -> int:
    con = db.connect()
    run_id = "check-" + uuid.uuid4().hex[:8]
    ok = True
    if args.preflight or not args.post:
        client = Client(con, budget=10, keep_raw=False)
        ok &= record(con, run_id, preflight(con, client, load_areas(), db.DB_PATH), "preflight")
    if args.post or not args.preflight:
        ok &= record(con, run_id, postcheck(con, top_n=args.top), "postcheck")
    con.close()
    log.info("checks %s", "passed" if ok else "FAILED")
    return 0 if ok else 1


def cmd_selftest(args) -> int:
    return 0 if selftest(args.repo, keep=args.keep) else 1


def cmd_metrics(_args) -> int:
    con = db.connect()
    rows = con.execute("""SELECT name, value, target, ok, severity FROM metric
                          WHERE measured_at = (SELECT max(measured_at) FROM metric) ORDER BY ok NULLS LAST, name""").fetchall()
    if not rows:
        print("no metrics yet: run `corpus process`")
    for name, value, target, ok, sev in rows:
        flag = "ok " if ok else ("FAIL" if ok is False and sev == "error" else "WARN" if ok is False else "    ")
        print(f"{flag:<5} {name:<36} {value if value is None else f'{value:.4g}':>10}  {target or ''}")
    con.close()
    return 0


def cmd_snapshot(_args) -> int:
    con = db.connect()
    info = compute_version(con)
    stored = current_version(con)
    print(f"data version {info['version']}  ({info['n_docs']} docs, {info['n_projects']} projects)"
          + ("" if stored == info["version"] else f"  [not yet recorded: last recorded {stored}; run `corpus process`]"))
    print(dvc_hint(info["version"]))
    con.close()
    return 0


def cmd_status(args) -> int:
    con = db.connect()
    print("hot projects per area (rank, repo, stars gained in 30 days):")
    cur = None
    for area, rank, repo, stars, s30, burst in con.execute(
            "SELECT area, rank, repo_name, stars, stars_30d, burst FROM area_hot").fetchall():
        if area != cur:
            cur = area
            print(f"\n  {area}")
        if rank is None or rank <= args.top:
            print(f"    {str(rank or 'seed'):>4}  {repo:<42} {stars or 0:>7}  +{s30 or 0:<5} {'BURST' if burst else ''}")
    n_hot = con.execute("SELECT count(*) FROM area_member WHERE status IN ('hot','seed')").fetchone()[0]
    n_ret = con.execute("SELECT count(*) FROM area_member WHERE status = 'retained'").fetchone()[0]
    print(f"\n{n_hot} hot/seed + {n_ret} retained projects tracked; data version {current_version(con)}")
    for t in ["raw_fetch", "doc", "doc_current", "source_cursor", "ingest_run", "health_check", "metric"]:
        print(f"{t:<16} {con.execute(f'SELECT count(*) FROM {t}').fetchone()[0]:>8} rows")
    for row in con.execute("SELECT kind, finished_at, quota_used, n_docs_new, n_docs_changed, data_version, error FROM ingest_run "
                           "ORDER BY started_at DESC LIMIT 4").fetchall():
        print(f"last {row[0]:<8} {row[1]}  points {row[2]}  +{row[3]} ~{row[4]}  v={row[5]}  {row[6] or ''}")
    failed = con.execute("SELECT name, detail FROM health_check WHERE NOT ok AND checked_at = (SELECT max(checked_at) FROM health_check)").fetchall()
    print(f"last checks: {'all ok' if not failed else failed}")
    print("\ncurrent docs per type:")
    for row in con.execute("SELECT doc_type, count(*), count(DISTINCT repo_id), max(event_time) "
                           "FROM doc_current GROUP BY 1 ORDER BY 1").fetchall():
        print(f"  {row[0]:<14} {row[1]:>6} docs  {row[2]:>4} repos  newest {row[3]}")
    return 0


def cmd_export(args) -> int:
    con = db.connect()
    where, params = ["valid_to IS NULL"], []
    if args.since:
        where.append("valid_from >= ?")
        params.append(args.since)
    if args.type:
        where.append("doc_type IN (SELECT unnest(?))")
        params.append(args.type.split(","))
    cur = con.execute(f"SELECT * FROM doc WHERE {' AND '.join(where)} ORDER BY domain, repo_name, doc_type, doc_id", params)
    cols = [c[0] for c in cur.description]
    n = 0
    with open(args.out, "w", encoding="utf-8") as f:
        for row in cur.fetchall():
            rec = dict(zip(cols, row))
            rec["meta"] = json.loads(rec["meta"]) if rec.get("meta") else {}
            f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
            n += 1
    log.info("wrote %d docs to %s (data version %s)", n, args.out, current_version(con))
    return 0


def cmd_export_metrics(args) -> int:
    con = db.connect()
    counts = metrics_db.build(con, args.out)
    con.close()
    print(f"wrote {args.out}: " + ", ".join(f"{k}={v}" for k, v in counts.items()))
    return 0


def cmd_export_areas(args) -> int:
    """Tracked projects per area in the collector's domains.yaml shape, so the two can be kept in step."""
    con = db.connect()
    areas = load_areas()
    out = {"domains": {}}
    for a in areas:
        repos = [r for r, area in members(con, areas) if area == a.name]
        out["domains"][a.name] = {"description": a.description, "repos": repos, "packages": {}}
    with open(args.out, "w", encoding="utf-8") as f:
        f.write(f"# generated by `corpus export-areas` at {utcnow().isoformat()}; edit config/areas.yaml, not this file\n")
        yaml.safe_dump(out, f, sort_keys=False, allow_unicode=True, width=120)
    log.info("wrote %d projects in %d areas to %s", sum(len(d['repos']) for d in out['domains'].values()), len(areas), args.out)
    return 0


def main(argv=None) -> int:
    setup_logging()
    p = argparse.ArgumentParser(prog="corpus")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init").set_defaults(fn=lambda a: (db.connect().close(), 0)[1])

    def select_args(sp):
        sp.add_argument("--top", type=int, default=20, help="hot projects kept per area")
        sp.add_argument("--pool", type=int, default=40, help="candidates measured per area (GitHub points)")
        sp.add_argument("--areas", help="comma-separated subset of areas (default: all)")

    def ingest_args(sp):
        sp.add_argument("--all", action="store_true", help="ignore the schedule, refresh everything")
        sp.add_argument("--source", help="comma-separated subset of: " + ",".join(SOURCES))
        sp.add_argument("--budget", type=int, help="max GitHub points per step (the client waits for hourly resets anyway)")
        sp.add_argument("--no-raw", action="store_true", help="do not keep raw API payloads")

    for name in ("select", "rank"):
        k = sub.add_parser(name)
        select_args(k)
        k.add_argument("--budget", type=int)
        k.set_defaults(fn=cmd_select)
    for name in ("ingest", "run"):
        r = sub.add_parser(name)
        ingest_args(r)
        r.set_defaults(fn=cmd_ingest)
    sub.add_parser("process").set_defaults(fn=cmd_process)
    sub.add_parser("publish").set_defaults(fn=cmd_publish)
    d = sub.add_parser("daemon")
    select_args(d)
    ingest_args(d)
    d.add_argument("--interval-hours", type=float, default=24.0, help="time between the starts of two cycles")
    d.add_argument("--max-runs", type=int, default=0, help="stop after N cycles (0 = forever)")
    d.add_argument("--force-rank", action="store_true", help="select even if the last select was < 20 h ago")
    d.set_defaults(fn=cmd_daemon)
    c = sub.add_parser("check")
    c.add_argument("--preflight", action="store_true")
    c.add_argument("--post", action="store_true")
    c.add_argument("--top", type=int, default=20)
    c.set_defaults(fn=cmd_check)
    t = sub.add_parser("selftest")
    t.add_argument("--repo", default="astral-sh/uv")
    t.add_argument("--keep", action="store_true", help="keep the temp database for inspection")
    t.set_defaults(fn=cmd_selftest)
    sub.add_parser("metrics").set_defaults(fn=cmd_metrics)
    sub.add_parser("snapshot").set_defaults(fn=cmd_snapshot)
    pn = sub.add_parser("pin", help="dvc add + push, git commit + tag corpus_<version> (what the daemon does with CORPUS_DVC=1)")
    pn.add_argument("--repo", default=os.environ.get("CORPUS_REPO", str(db.DB_PATH.parent.parent)))
    pn.add_argument("--no-push", action="store_true", help="skip dvc push")
    pn.add_argument("--git-push", action="store_true", help="also git push --atomic the commit and the tag")
    pn.set_defaults(fn=cmd_pin)
    s = sub.add_parser("status")
    s.add_argument("--top", type=int, default=10, help="rows shown per area")
    s.set_defaults(fn=cmd_status)
    e = sub.add_parser("export")
    e.add_argument("--out", required=True)
    e.add_argument("--since", help="only docs observed at/after this ISO timestamp (incremental pull)")
    e.add_argument("--type", help="comma-separated doc types")
    e.set_defaults(fn=cmd_export)
    em = sub.add_parser("export-metrics", help="rebuild data/fomo.duckdb (the metrics views the agent queries) from the corpus tables")
    em.add_argument("--out", default=str(db.DB_PATH.parent / "fomo.duckdb"))
    em.set_defaults(fn=cmd_export_metrics)
    x = sub.add_parser("export-areas")
    x.add_argument("--out", default="data/domains_auto.yaml")
    x.set_defaults(fn=cmd_export_areas)
    args = p.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
