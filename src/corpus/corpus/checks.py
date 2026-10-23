"""Built-in checks.

preflight(): before a cycle - config, token, API reachability, quota, disk, schema. Fails fast.
postcheck(): after a cycle - invariants the data must satisfy. Never stops the daemon; every
result is logged and written to health_check so the dashboard and `corpus check` can show it.
"""
from __future__ import annotations

import logging
import re
import shutil
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from .clean import RESIDUE
from .client import Client, utcnow
from .config import Area
from .store import MIN_CHARS

log = logging.getLogger("corpus.checks")
NAME_RE = re.compile(r"^[\w.-]+/[\w.-]+$")


@dataclass
class Check:
    name: str
    ok: bool
    detail: str = ""
    severity: str = "error"      # error | warn


def preflight(con, client: Client, areas: list[Area], db_path: Path, min_points: int = 500) -> list[Check]:
    out = []
    out.append(Check("config.areas", bool(areas), f"{len(areas)} areas"))
    names = [a.name for a in areas]
    out.append(Check("config.unique_names", len(names) == len(set(names)), "duplicate area names" if len(names) != len(set(names)) else ""))
    bad = [a.name for a in areas if not a.topics]
    out.append(Check("config.topics", not bad, f"areas without topics: {bad}" if bad else ""))
    bad_seeds = [s for a in areas for s in a.seeds if not NAME_RE.match(s)]
    out.append(Check("config.seeds", not bad_seeds, f"seeds must be owner/name: {bad_seeds}" if bad_seeds else ""))
    out.append(Check("env.github_token", client.has_token, "token found (value not logged)" if client.has_token else
                     "no token in .env (GITHUB_TOKEN) or secrets/github_token: 60 requests/hour is not enough"))
    rl = client.rate_limit()
    if rl is None:
        out.append(Check("api.github", False, "GET /rate_limit failed"))
    else:
        core = (rl.get("core") or {}).get("remaining")
        search = (rl.get("search") or {}).get("remaining")
        out.append(Check("api.github", True, f"core {core} left, search {search} left"))
        out.append(Check("api.quota", core is None or core >= min_points,
                         f"only {core} core points left; the cycle will wait for the reset", "warn"))
    free_gb = shutil.disk_usage(db_path.parent if db_path.parent.exists() else ".").free / 1e9
    out.append(Check("disk.free", free_gb >= 1, f"{free_gb:.1f} GB free"))
    try:
        con.execute("SELECT 1 FROM doc LIMIT 0")
        con.execute("SELECT 1 FROM area_member LIMIT 0")
        out.append(Check("db.schema", True))
    except Exception as e:  # noqa: BLE001
        out.append(Check("db.schema", False, repr(e)[:200]))
    return out


def postcheck(con, now: datetime | None = None, top_n: int | None = None) -> list[Check]:
    now = now or utcnow()
    out = []

    def one(sql, *params):
        return con.execute(sql, list(params)).fetchone()[0]

    n_hot = one("SELECT count(*) FROM area_member WHERE status IN ('hot','seed')")
    out.append(Check("rank.has_hot", n_hot > 0, f"{n_hot} hot/seed projects"))
    if top_n:
        over = one("SELECT count(*) FROM (SELECT area FROM area_member WHERE status = 'hot' GROUP BY 1 HAVING count(*) > ?)", top_n)
        out.append(Check("rank.top_n", over == 0, f"{over} areas exceed top {top_n}"))
    stale = one("SELECT count(*) FROM area_member WHERE status = 'retained' AND last_hot_at < ?", now - timedelta(days=366))
    out.append(Check("rank.retention", stale == 0, f"{stale} retained rows older than 365 d"))
    empty = one("SELECT count(*) FROM area_member WHERE status IN ('hot','seed') AND stars_30d IS NULL")
    out.append(Check("rank.velocity_measured", empty == 0, f"{empty} hot projects without a 30-day star count", "warn"))

    dup = one("SELECT count(*) FROM (SELECT doc_id FROM doc WHERE valid_to IS NULL GROUP BY 1 HAVING count(*) > 1)")
    out.append(Check("doc.one_current_version", dup == 0, f"{dup} doc_ids with two current versions"))
    short = one("SELECT count(*) FROM doc WHERE valid_to IS NULL AND length(text) < ?", MIN_CHARS)
    out.append(Check("doc.min_length", short == 0, f"{short} current docs shorter than {MIN_CHARS} chars"))
    orphan = one("SELECT count(*) FROM doc WHERE valid_to IS NULL AND (repo_id IS NULL OR domain IS NULL)")
    out.append(Check("doc.has_repo_and_area", orphan == 0, f"{orphan} docs without repo_id or area"))
    future = one("SELECT count(*) FROM doc WHERE event_time > ? OR valid_from > ?", now + timedelta(days=1), now + timedelta(minutes=5))
    out.append(Check("doc.no_future_timestamps", future == 0, f"{future} docs dated in the future"))
    bad_hash = one("SELECT count(*) FROM doc WHERE valid_to IS NULL AND content_hash != sha256(text)")
    out.append(Check("doc.hash_matches_text", bad_hash == 0, f"{bad_hash} docs whose hash does not match their text"))
    html = one("SELECT count(*) FROM doc WHERE valid_to IS NULL AND regexp_matches(text, ?, 'si')", RESIDUE.pattern)
    out.append(Check("doc.cleaned", html == 0, f"{html} docs still contain HTML tags/comments", "warn"))
    closed = one("SELECT count(*) FROM doc WHERE valid_to IS NOT NULL AND valid_to < valid_from")
    out.append(Check("doc.version_order", closed == 0, f"{closed} versions closed before they opened"))

    tracked = one("SELECT count(DISTINCT repo_name) FROM area_member")
    with_readme = one("SELECT count(DISTINCT repo_name) FROM doc WHERE valid_to IS NULL AND doc_type = 'readme'")
    share = (with_readme / tracked) if tracked else 1.0
    out.append(Check("coverage.readme", share >= 0.9 or tracked == 0, f"{with_readme}/{tracked} tracked projects have a README ({share:.0%})", "warn"))
    bad_cursor = one("SELECT count(*) FROM source_cursor WHERE next_due_at < last_run_at")
    out.append(Check("cursor.order", bad_cursor == 0, f"{bad_cursor} cursors due before their last run"))
    last = con.execute("SELECT kind, error, quota_used FROM ingest_run ORDER BY started_at DESC LIMIT 2").fetchall()
    errs = [f"{k}: {e}" for k, e, _ in last if e]
    out.append(Check("run.no_error", not errs, "; ".join(errs), "warn"))
    return out


def record(con, run_id: str, checks: list[Check], phase: str) -> bool:
    """Log and persist. Returns True when no error-severity check failed."""
    now = utcnow()
    ok_all = True
    for c in checks:
        con.execute("INSERT INTO health_check VALUES (?, ?, ?, ?, ?, ?, ?)",
                    [run_id, phase, now, c.name, c.ok, c.severity, c.detail])
        if c.ok:
            log.info("check %-28s ok   %s", c.name, c.detail)
        elif c.severity == "warn":
            log.warning("check %-28s WARN %s", c.name, c.detail)
        else:
            log.error("check %-28s FAIL %s", c.name, c.detail)
            ok_all = False
    return ok_all
