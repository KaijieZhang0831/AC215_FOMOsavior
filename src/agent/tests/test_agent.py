"""Offline tests for the SQL guard, matching, and the benchmark pipeline.

Builds a small synthetic snapshot with the metrics schema the corpus exports, so every gold SQL
in the benchmark actually runs. No network or LLM credentials needed.
"""
import json
from datetime import date

import pytest

from agent import sqlguard
from agent.baseline import Answer, answer
from agent.evaluate import evaluate, fill_expected, rows_match, score

# fixtures db_path, con and bench live in conftest.py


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


def test_ties_and_required_columns():
    q = {"id": "t", "expected_behavior": "answer",
         "compare": {"order_matters": True, "ties": "stars", "required_columns": ["repo", "stars"]},
         "expected_result": {"columns": ["repo", "stars", "forks"], "rows": [["a", 9, 1], ["b", 5, 2], ["c", 5, 3]]}}

    def ok(rows):
        return score(q, Answer("answer", rows=rows))
    assert ok([("a", 9), ("c", 5), ("b", 5)])           # b and c tie on stars: either order
    assert not ok([("b", 5), ("a", 9), ("c", 5)])       # but a has to come first
    assert ok([("a", 9, 1), ("b", 5, 2), ("c", 5, 3)])  # the optional forks column may be there too


def test_unknown_compare_rule_is_an_error_not_ignored(con):
    bench = {"version": "t", "snapshot_date": "2026-10-15", "questions": [
        {"id": "x", "category": "c", "question": "q", "expected_behavior": "answer",
         "gold_sql": "SELECT 1 AS n", "compare": {"key_columns": ["n"]}}]}
    with pytest.raises(ValueError, match="key_columns"):
        evaluate(bench, con, agent="gold")


# ---------- benchmark pipeline ----------

def test_all_gold_sql_runs_and_gold_agent_scores_100(con, bench):
    """The pipeline: fill expected results, score, skip disabled items. expected_result comes from
    the gold SQL itself here, so this cannot show the SQL is right; test_gold_sql.py does that."""
    n = fill_expected(bench, con)
    assert n == 13  # 19 gold SQL targets, minus 6 in disabled questions
    report = evaluate(bench, con, agent="gold")
    wrong = [i for i in report["items"] if i["result"] != "correct"]
    assert not wrong, wrong
    assert len(report["skipped"]) == 7
    for q in bench["questions"]:  # disabled questions keep SQL that runs, for when their data is collected
        if q.get("disabled") and q.get("gold_sql"):
            sqlguard.run(con, q["gold_sql"])


def test_zun_gold_sql_runs_and_gold_agent_scores_100(con, bench_zun):
    assert fill_expected(bench_zun, con) == 1  # only ovw_001: the other 4 need forks or PyPI downloads
    report = evaluate(bench_zun, con, agent="gold")
    assert report["scoring"] == "result rows"  # a gold-SQL benchmark, not a rubric one
    wrong = [i for i in report["items"] if i["result"] != "correct"]
    assert not wrong, wrong
    assert [i["id"] for i in report["items"]] == ["ovw_001"]
    assert {s["id"] for s in report["skipped"]} == {"rank_004", "cmp_004", "cmp_005", "cross_004"}
    # with "disabled" removed (once their data is collected) all 5 gold SQL still score 100%
    enabled = {**bench_zun, "questions": [{k: v for k, v in q.items() if k != "disabled"}
                                          for q in bench_zun["questions"]]}
    assert fill_expected(enabled, con) == 4  # ovw_001 was already filled above
    report = evaluate(enabled, con, agent="gold")
    assert len(report["items"]) == 5 and all(i["result"] == "correct" for i in report["items"]), report["items"]


def test_gold_sql_benchmarks_do_not_share_ids(bench, bench_zun):
    """Each file is evaluated on its own (--bench), so no question may be in both."""
    assert not {q["id"] for q in bench["questions"]} & {q["id"] for q in bench_zun["questions"]}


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
