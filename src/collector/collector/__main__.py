"""Collector CLI.

  python -m collector init             create/upgrade the DuckDB schema
  python -m collector run              scheduled refresh: GitHub (by scheduler) + HN + PyPI
  python -m collector run --all        refresh every repo regardless of schedule
  python -m collector status           row counts and freshness per table
"""
from __future__ import annotations

import argparse
import os
import sys
import uuid

from . import db
from .config import load_domains
from .github import GitHub, collect_repo
from .hn import collect_hn
from .pypi import collect_pypi, link_package
from .scheduler import Job, plan


def cmd_run(args) -> int:
    con = db.connect()
    domains = load_domains()
    budget = int(os.environ.get("MAX_API_CALLS_PER_RUN", 500))
    if args.all:
        jobs = [Job(r, d.name, "manual", 0) for d in domains for r in d.repos]
    else:
        jobs = plan(con, domains, budget)
    run_id = uuid.uuid4().hex[:12]
    print(f"run {run_id}: {len(jobs)} repos scheduled (budget {budget} calls)")

    gh = GitHub()
    for j in jobs:
        if gh.calls >= budget:
            print("budget exhausted, stopping")
            break
        log = collect_repo(con, gh, j.full_name, j.domain, run_id, j.tier)
        status = log["error"] or f"+{log['new_events']} events, stars {log['stars_after']}"
        print(f"  [{j.tier:>8}] {j.full_name}: {status}")
        if log["repo_id"] and not args.skip_hn:
            try:
                collect_hn(con, log["repo_id"], j.full_name)
            except Exception as e:
                print(f"    HN failed: {e!r}")

    if not args.skip_pypi:
        for d in domains:
            for pkg, repo in d.packages.items():
                link_package(con, pkg, repo)
                try:
                    n = collect_pypi(con, pkg)
                    print(f"  pypi {pkg}: {n} days")
                except Exception as e:
                    print(f"  pypi {pkg} failed: {e!r}")

    print(f"done: {gh.calls} GitHub API calls, rate limit left {gh.rate_limit_left}")
    con.close()
    return 0


def cmd_status(_args) -> int:
    con = db.connect()
    for t in ["repo_meta", "repo_snapshots", "repo_events", "hn_stories",
              "packages", "pypi_daily_downloads", "ingestion_log"]:
        n = con.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
        print(f"{t:<22} {n:>8} rows")
    last = con.execute("SELECT max(fetched_at) FROM ingestion_log").fetchone()[0]
    print(f"last fetch: {last}")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="collector")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init").set_defaults(fn=lambda a: (db.connect().close(), 0)[1])
    r = sub.add_parser("run")
    r.add_argument("--all", action="store_true", help="ignore the scheduler, refresh everything")
    r.add_argument("--skip-hn", action="store_true")
    r.add_argument("--skip-pypi", action="store_true")
    r.set_defaults(fn=cmd_run)
    sub.add_parser("status").set_defaults(fn=cmd_status)
    args = p.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
