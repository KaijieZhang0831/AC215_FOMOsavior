"""Live smoke test: fetch one real project into a throwaway database, verify, delete.

Costs a handful of GitHub points. Proves the whole path works against the real APIs:
state check (GraphQL) -> README / releases / HN fetch -> cleaning -> versioning -> invariants.
"""
from __future__ import annotations

import logging
import shutil
import tempfile
from pathlib import Path

from . import db
from .checks import Check, postcheck
from .client import Client, utcnow
from .pipeline import run_repo
from .sources.repo import refresh_repos
from .store import MIN_CHARS

log = logging.getLogger("corpus.selftest")
DEFAULT_REPO = "astral-sh/uv"


def selftest(repo: str = DEFAULT_REPO, session=None, keep: bool = False) -> bool:
    tmp = Path(tempfile.mkdtemp(prefix="corpus-selftest-"))
    con = db.connect(tmp / "selftest.duckdb")
    client = Client(con, session=session, budget=60, keep_raw=True)
    checks: list[Check] = []
    try:
        now = utcnow()
        state = refresh_repos(con, client, [(repo, "selftest")], now).get(repo.lower())
        checks.append(Check("state.graphql", bool(state and state.repo_id), f"{repo}: id {state.repo_id if state else None}"))
        if not state:
            return _finish(checks)

        counts, status = run_repo(con, client, state, now, force=True)
        checks.append(Check("fetch.sources_ok", all(v == "ok" for v in status.values()), str(status)))
        checks.append(Check("fetch.docs_written", counts["new"] > 0, f"+{counts['new']} docs"))

        rd = con.execute("SELECT text, n_chars, event_time, content_hash = sha256(text), repo_id, domain FROM doc_current "
                         "WHERE doc_type = 'readme'").fetchone()
        checks.append(Check("readme.present", rd is not None, "" if rd else "no README document"))
        if rd:
            text = rd[0]
            checks.append(Check("readme.cleaned", "<img" not in text and "<!--" not in text and "shields.io" not in text,
                                f"{rd[1]} chars"))
            checks.append(Check("readme.min_length", rd[1] >= MIN_CHARS))
            checks.append(Check("readme.fields", rd[2] is not None and rd[3] and rd[4] and rd[5] == "selftest",
                                "event_time, hash, repo_id, area"))
        n_rel = con.execute("SELECT count(*) FROM doc_current WHERE doc_type = 'release_note'").fetchone()[0]
        n_hn = con.execute("SELECT count(*) FROM doc_current WHERE doc_type = 'hn_story'").fetchone()[0]
        checks.append(Check("fetch.counts", True, f"{n_rel} release notes, {n_hn} HN threads", "warn"))

        # second pass: nothing changed -> no new versions, (almost) no quota
        before, q0 = con.execute("SELECT count(*) FROM doc").fetchone()[0], client.quota_used
        counts2, _ = run_repo(con, client, state, now, force=True)
        after = con.execute("SELECT count(*) FROM doc").fetchone()[0]
        checks.append(Check("versioning.idempotent", after == before and counts2["new"] == 0 and counts2["changed"] == 0,
                            f"{after - before} new rows on an unchanged re-fetch"))
        checks.append(Check("versioning.cheap_refetch", client.quota_used - q0 <= 1, f"{client.quota_used - q0} points for the re-fetch"))

        con.execute("INSERT INTO area_member VALUES ('selftest', ?, 'hot', 1, ?, 0, false, NULL, NULL, ?, ?, ?)",
                    [state.repo_name, state.stars, now, now, now])
        post = postcheck(con, now=now, top_n=20)
        bad = [c.name for c in post if not c.ok and c.severity == "error"]
        checks.append(Check("invariants", not bad, f"failed: {bad}" if bad else f"{len(post)} checks"))
        checks.append(Check("quota", True, f"{client.quota_used} GitHub points, {client.calls} requests", "warn"))
        return _finish(checks)
    except Exception as e:  # noqa: BLE001
        checks.append(Check("exception", False, repr(e)[:300]))
        return _finish(checks)
    finally:
        con.close()
        if keep:
            log.info("kept %s", tmp)
        else:
            shutil.rmtree(tmp, ignore_errors=True)


def _finish(checks: list[Check]) -> bool:
    ok = True
    for c in checks:
        if c.ok:
            log.info("selftest %-26s ok   %s", c.name, c.detail)
        elif c.severity == "warn":
            log.warning("selftest %-26s WARN %s", c.name, c.detail)
        else:
            log.error("selftest %-26s FAIL %s", c.name, c.detail)
            ok = False
    log.info("selftest %s", "passed" if ok else "FAILED")
    return ok
