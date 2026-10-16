"""Offline tests for the SQL guard, matching, and the benchmark pipeline.

Builds a small synthetic snapshot with the collector's schema, so every gold SQL
in the benchmark actually runs. No network or LLM credentials needed.
"""
import copy
import json
from datetime import date, timedelta
from pathlib import Path

import duckdb
import pytest

from agent import sqlguard
from agent.baseline import answer
from agent.evaluate import evaluate, fill_expected, rows_match

ROOT = Path(__file__).resolve().parents[3]
SCHEMA = ROOT / "src/collector/collector/schema.sql"
BENCH = ROOT / "benchmark/questions_ms2.json"


@pytest.fixture(scope="module")
def db_path(tmp_path_factory):
    p = tmp_path_factory.mktemp("db") / "fomo.duckdb"
    con = duckdb.connect(str(p))
    con.execute(SCHEMA.read_text())
    repos = [(1, "astral-sh/uv", "python-packaging", "2023-10-01"),
             (2, "python-poetry/poetry", "python-packaging", "2018-02-28"),
             (3, "pdm-project/pdm", "python-packaging", "2019-12-27"),
             (10, "surrealdb/surrealdb", "rust-database", "2021-08-01"),
             (11, "tikv/tikv", "rust-database", "2016-01-01"),
             (12, "new/rustdb", "rust-database", "2026-03-01"),
             (13, "old/deaddb", "rust-database", "2019-01-01")]
    for rid, name, dom, created in repos:
        con.execute("INSERT INTO repo_meta VALUES (?, ?, ?, 'Rust', ?, now())", [rid, name, dom, created])
    start = date(2026, 4, 1)
    for d in range(197):  # 2026-04-01 .. 2026-10-14
        day = start + timedelta(days=d)
        for rid, *_ in repos:
            stars = 1000 * rid + d * (rid % 5 + 1)
            con.execute("INSERT INTO repo_snapshots VALUES (?, CAST(? AS TIMESTAMP) + INTERVAL 12 HOUR, ?, ?, 0, ?, NULL)",
                        [rid, day, stars, stars // 10, rid == 13])
            if rid != 13 and d % (rid % 3 + 1) == 0:
                con.execute("INSERT INTO repo_events VALUES (?, ?, 'PushEvent', NULL, NULL, ?)", [f"p{rid}-{d}", rid, day])
            if rid in (1, 2, 3) and d % 7 == rid:
                con.execute("INSERT INTO repo_events VALUES (?, ?, 'PullRequestEvent', 'closed', true, ?)", [f"m{rid}-{d}", rid, day])
            if rid in (1, 10) and d % 30 == 5:
                con.execute("INSERT INTO repo_events VALUES (?, ?, 'ReleaseEvent', 'published', NULL, ?)", [f"r{rid}-{d}", rid, day])
        for pkg, rid in [("uv", 1), ("poetry", 2), ("pdm", 3)]:
            con.execute("INSERT OR IGNORE INTO packages VALUES (?, ?)", [pkg, rid])
            con.execute("INSERT INTO pypi_daily_downloads VALUES (?, ?, ?)", [pkg, day, 10000 * rid + d])
    for sid, rid, score, day in [(100, 10, 250, "2026-09-20"), (101, 11, 80, "2026-10-01"),
                                 (102, 1, 500, "2026-08-01"), (103, 2, 120, "2026-09-01")]:
        con.execute("INSERT INTO hn_stories VALUES (?, ?, 't', 'u', ?, 10, ?, now())", [sid, rid, score, day])
    con.close()
    return p


@pytest.fixture
def con(db_path):
    c = sqlguard.connect_readonly(db_path)
    yield c
    c.close()


@pytest.fixture
def bench():
    return copy.deepcopy(json.loads(BENCH.read_text()))


# ---------- guard ----------

@pytest.mark.parametrize("sql", ["DROP TABLE repos", "SELECT 1; DELETE FROM repos",
                                 "COPY repos TO 'x.csv'", "ATTACH 'x.db'", "", "PRAGMA version"])
def test_guard_rejects(sql):
    with pytest.raises(sqlguard.UnsafeSQL):
        sqlguard.check(sql)


def test_guard_allows_select_and_with():
    assert sqlguard.check("WITH x AS (SELECT 1) SELECT * FROM x;") == "WITH x AS (SELECT 1) SELECT * FROM x"


def test_readonly_connection_blocks_file_access(con):
    with pytest.raises(Exception):
        con.execute("SELECT * FROM read_csv('/etc/passwd')").fetchall()


# ---------- matching ----------

def test_rows_match_ignores_extra_columns_and_order():
    gold = [["uv", 10], ["pdm", 5]]
    assert rows_match([("pdm", 5, "x"), ("uv", 10, "y")], gold, order_matters=False)
    assert not rows_match([("pdm", 5), ("uv", 10)], gold, order_matters=True)
    assert not rows_match([("uv", 10)], gold)


# ---------- benchmark pipeline ----------

def test_all_gold_sql_runs_and_gold_agent_scores_100(con, bench):
    n = fill_expected(bench, con)
    assert n == 19
    report = evaluate(bench, con, agent="gold")
    wrong = [i for i in report["items"] if i["result"] != "correct"]
    assert not wrong, wrong


def test_baseline_with_fake_llm(con, bench):
    fill_expected(bench, con)
    q = next(q for q in bench["questions"] if q["id"] == "rank_001")

    def fake_llm(prompt):
        assert "repo_daily_metrics" in prompt and "pypi.downloads" in prompt
        return json.dumps({"behavior": "answer", "sql": q["gold_sql"], "message": ""})

    a = answer(q["question"], con, llm=fake_llm, today=date(2026, 10, 15))
    assert a.error is None and len(a.rows) == 4  # only 4 rust-database repos in the synthetic data

    report = evaluate({**bench, "questions": [q]}, con, llm=fake_llm)
    assert report["per_category"]["ranking_growth"] == {"correct": 1}


def test_baseline_unsafe_sql_is_wrong_not_crash(con, bench):
    fill_expected(bench, con)
    q = next(q for q in bench["questions"] if q["id"] == "rank_001")
    bad = lambda p: json.dumps({"behavior": "answer", "sql": "DROP TABLE repos"})
    report = evaluate({**bench, "questions": [q]}, con, llm=bad)
    assert report["items"][0]["result"] == "wrong" and "UnsafeSQL" in report["items"][0]["error"]
