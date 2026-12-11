"""Every gold SQL in questions_ms2.json, checked against an independent computation.

The synthetic snapshot (agent/fakes.py) is generated from closed-form rules, so the answer to
each question can be worked out in plain Python from those rules. Comparing it with what the
gold SQL returns on the same database checks the SQL's logic (windows, joins, filters,
grouping). test_agent.py fills expected_result from the gold SQL itself, so it can only show
that the pipeline works. Disabled questions are checked too, so they are ready to re-enable.
The windows are those of the fa1124 refresh (ending 2026-10-27); the synthetic data ends on
2026-10-14, so window days after that have no rows. 30-day gains come from repo_trends.
"""
from datetime import date

import pytest

from agent import sqlguard
from agent.evaluate import _norm
from agent.fakes import REPOS

# ---------- the generator's rules (agent/fakes.py with its defaults: 2026-04-01..2026-10-14) ----------

START, LAST = date(2026, 4, 1), 196   # day index d = days since START
NAME = {rid: n for rid, n, _, _ in REPOS}
DOMAIN = {rid: d for rid, _, d, _ in REPOS}
CREATED = {rid: date.fromisoformat(c) for rid, _, _, c in REPOS}
PACKAGE = {1: "uv", 2: "poetry", 3: "pdm"}
HN = [(10, 250, "2026-09-20"), (11, 80, "2026-10-01"), (1, 500, "2026-08-01"), (2, 120, "2026-09-01")]
RUST = [r for r in NAME if DOMAIN[r] == "rust-database"]
PY = [r for r in NAME if DOMAIN[r] == "python-packaging"]
ARCHIVED = {13}


def day(s): return (date.fromisoformat(s) - START).days
def growth(rid): return rid % 5 + 1
def stars(rid, d): return 1000 * rid + d * growth(rid)
def stars_new(rid, d): return growth(rid) if d >= 1 else 0
def forks_new(rid, d): return stars(rid, d) // 10 - stars(rid, d - 1) // 10 if d >= 1 else 0
def pushes(rid, d): return int(rid not in ARCHIVED and d % (rid % 3 + 1) == 0)
def prs_merged(rid, d): return int(rid in (1, 2, 3) and d % 7 == rid)
def releases(rid, d): return int(rid in (1, 10) and d % 30 == 5)
def downloads(rid, d): return 10000 * rid + d
def total(f, rid, first, last): return sum(f(rid, d) for d in range(day(first), min(day(last), LAST) + 1))  # no data after LAST
def stars30(rid): return 30 * growth(rid)   # repo_trends.stars_30d of a hot or seed row (fakes.py)
RETAINED = {13}                            # old/deaddb: retained, its stars_30d is stale and excluded
def hn_scores(rid, since, before, min_score=0): return [s for r, s, p in HN if r == rid and since <= p < before and s >= min_score]
def top(rows, n, col=-1): return sorted(rows, key=lambda r: -r[col])[:n]


def monthly_prs(rid):
    starts = [date(2026, m, 1) for m in range(4, 11)]
    return [(NAME[rid], a.isoformat(), sum(prs_merged(rid, d) for d in range((a - START).days, (b - START).days)))
            for a, b in zip(starts, starts[1:])]


def weekly_stars(rid, first="2026-09-02"):
    """8 weekly buckets from `first`; buckets after the last day of data have no rows."""
    out = []
    for w in range(8):
        days = [day(first) + 7 * w + i for i in range(7) if day(first) + 7 * w + i <= LAST]
        if days:
            out.append((NAME[rid], w, sum(stars_new(rid, d) for d in days)))
    return out


# ---------- the answers, keyed by question id ("id#n" = its n-th interpretation) ----------

EXPECTED = {
    "rank_001": top([(NAME[r], stars30(r)) for r in RUST if r not in RETAINED], 5),
    "rank_002": top([(NAME[r], total(forks_new, r, "2026-09-28", "2026-10-27")) for r in PY], 3),
    "rank_003": top([(NAME[r], stars(r, LAST)) for r in RUST if CREATED[r] >= date(2026, 1, 1)], 5),
    "act_001": [(NAME[r],) for r in RUST if total(pushes, r, "2026-07-30", "2026-10-27") == 0],
    "act_002": [(NAME[r], total(releases, r, "2026-08-29", "2026-10-27")) for r in PY
                if total(releases, r, "2026-08-29", "2026-10-27") >= 1],
    "act_003": [(NAME[r],) for r in RUST if r in ARCHIVED],
    "cmp_001": [(NAME[r], total(stars_new, r, "2026-07-01", "2026-09-30")) for r in (1, 2)],
    "cmp_002": [row for r in (1, 3, 2) for row in monthly_prs(r)],
    "cmp_003": [row for r in (1, 2) for row in weekly_stars(r)],
    "cross_001": [(NAME[r], max(hn_scores(r, "2026-09-28", "2026-10-28", 100)), stars30(r))
                  for r in RUST if hn_scores(r, "2026-09-28", "2026-10-28", 100)],
    "cross_002": [(NAME[r], PACKAGE[r], total(downloads, r, "2026-09-01", "2026-09-30"),
                   total(stars_new, r, "2026-09-01", "2026-09-30")) for r in PY],
    "cross_003": top([(NAME[r], sum(hn_scores(r, "2026-07-30", "2026-10-28")), stars30(r))
                      for r in PY if hn_scores(r, "2026-07-30", "2026-10-28")], 1, col=1),
    "brk_003": [("2026-09", total(downloads, 1, "2026-09-01", "2026-09-30") / 30),
                ("2026-10-01..14", total(downloads, 1, "2026-10-01", "2026-10-14") / 14)],
    "clar_001#0": top([(NAME[r], stars(r, LAST)) for r in PY], 1),
    "clar_001#1": top([(PACKAGE[r], total(downloads, r, "2026-09-28", "2026-10-27")) for r in PY], 1),
    "clar_002#0": top([(NAME[r], total(stars_new, r, "2026-09-01", "2026-09-30")) for r in RUST], 5),
    "clar_002#1": top([(NAME[r], stars30(r)) for r in RUST if r not in RETAINED], 5),
    "clar_003#0": [(NAME[r],) for r in RUST if r not in ARCHIVED and total(pushes, r, "2026-09-28", "2026-10-27") >= 1],
    "clar_003#1": [(NAME[r],) for r in RUST if r not in ARCHIVED and total(releases, r, "2026-07-30", "2026-10-27") >= 1],
}


def gold_sql(bench) -> dict[str, tuple[str, bool]]:
    out = {}
    for q in bench["questions"]:
        if q.get("gold_sql"):
            out[q["id"]] = (q["gold_sql"], q.get("compare", {}).get("order_matters", False))
        for i, it in enumerate(q.get("interpretations", [])):
            out[f"{q['id']}#{i}"] = (it["gold_sql"], False)
    return out


def rows(r, ordered):
    r = [tuple(_norm(v) for v in row) for row in r]
    return r if ordered else sorted(r, key=repr)


def test_every_gold_sql_has_an_independent_answer(bench):
    """A new question needs its answer added here too, so it is checked the same way."""
    assert set(gold_sql(bench)) == set(EXPECTED)


@pytest.mark.parametrize("target", sorted(EXPECTED))
def test_gold_sql_matches_the_independent_answer(con, bench, target):
    sql, ordered = gold_sql(bench)[target]
    assert rows(sqlguard.run(con, sql).rows, ordered) == rows(EXPECTED[target], ordered)
