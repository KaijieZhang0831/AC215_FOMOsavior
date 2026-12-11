"""Offline tests for the SQL guard, matching, and the benchmark pipeline.

Builds a small synthetic snapshot with the metrics schema the corpus exports, so every gold SQL
in the benchmark actually runs. No network or LLM credentials needed.
"""
import importlib.util
import json
from datetime import date
from pathlib import Path

import pytest

from agent import sqlguard
from agent.baseline import Answer, answer
from agent.evaluate import evaluate, fill_expected, rows_match, score
from agent.rubric import is_rubric

ROOT = Path(__file__).resolve().parents[3]

# fixtures db_path, con, bench and bench_zun live in conftest.py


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
    n = fill_expected(bench, con, overwrite=True)  # the file holds fa1124 results; refill on synthetic data
    assert n == 11  # 19 gold SQL targets, minus 8 in disabled questions
    report = evaluate(bench, con, agent="gold")
    wrong = [i for i in report["items"] if i["result"] != "correct"]
    assert not wrong, wrong
    assert len(report["skipped"]) == 10
    for q in bench["questions"]:  # disabled questions keep SQL that runs, for when their data is collected
        if q.get("disabled") and q.get("gold_sql"):
            sqlguard.run(con, q["gold_sql"])


def test_zun_rubric_benchmark_is_complete_and_its_evidence_sql_runs(con, bench_zun):
    assert is_rubric(bench_zun) and len(bench_zun["questions"]) == 10
    pending = bench_zun["snapshot_date"] is None  # no frozen corpus snapshot yet: the file must say so
    assert not pending or "PENDING REAL-DATA VALIDATION" in bench_zun["status"]
    for q in bench_zun["questions"]:
        assert q["expected_behavior"] in ("answer", "partial", "clarify", "refuse"), q["id"]
        assert q["must_address"] and q["red_flags"] and q["reference_answer"], q["id"]
        w = q["window"]
        if pending:
            assert w["start"] is None and w["end"] is None, q["id"]
        else:
            assert w["start"] <= w["end"] <= bench_zun["snapshot_date"], q["id"]
        assert q["verified_by"] == [] and "disabled" not in q, q["id"]
        if q["expected_behavior"] == "refuse":
            assert q["refusal"], q["id"]
        # gold_sql (and each clarify interpretation's) is a reference query only: evaluate scores a rubric
        # file on behavior and the judge and never runs it. Its expected_result is TODO until it is filled on
        # the file's frozen snapshot (fa1124 since 2026-11-06), and verified_by stays empty until people check it
        refs = ([q] if "gold_sql" in q else []) + q.get("interpretations", [])
        assert all(r["expected_result"] == "TODO" or (not pending and {"columns", "rows"} <= set(r["expected_result"]))
                   for r in refs), q["id"]
        assert "gold_sql" not in q or q["metric_definition"], q["id"]
        # evidence_sql fills the [bracketed] template values; every query obeys the same rules
        for sql in q["evidence_sql"] + [r["gold_sql"] for r in refs]:
            # windows come from the data's own as_of, and current growth ignores retained rows'
            # stars_30d (kept from when they were last hot)
            assert "DATE '" not in sql and "TIMESTAMP '" not in sql, (q["id"], sql)
            assert "stars_30d" not in sql or "status IN ('hot', 'seed')" in sql, (q["id"], sql)
            sqlguard.run(con, sql)
    with pytest.raises(ValueError, match="gold-SQL benchmark"):
        evaluate(bench_zun, con, agent="gold")


def test_zun_rubric_benchmark_scores_behavior(con, bench_zun):
    expected = {q["question"]: q["expected_behavior"] for q in bench_zun["questions"]}

    def llm(p):  # plans each question with its expected behavior
        if p.startswith("TASK: answer"):
            return json.dumps({"answer": "an answer"})
        behavior = expected[next(q for q in expected if f"Question: {q}" in p)]
        sql = "SELECT 1 AS x" if behavior in ("answer", "partial") else ""
        return json.dumps({"behavior": behavior, "sql": sql, "message": "", "definition": "", "context_ids": []})

    # the real snapshot_date is pending; score against the synthetic snapshot's last day (agent/fakes.py).
    # This checks the behavior labels and the scoring path only: every question runs single-turn in a fresh
    # session, so the follow-up zun_q09 does not test conversational memory here, and gold_sql is not run.
    report = evaluate({**bench_zun, "snapshot_date": "2026-10-14"}, con, agent="workflow", llm=llm)
    assert report["scoring"] == "behavior + rubric" and not report["skipped"]
    assert [i["result"] for i in report["items"]] == ["correct"] * 10, report["items"]


def test_benchmark_ids_are_unique_across_files():
    """Each file is evaluated on its own (--bench) and qa_pairs.jsonl merges them, so no id may repeat."""
    ids = [q["id"] for p in sorted((ROOT / "benchmark/questions").glob("questions_*.json"))
           for q in json.loads(p.read_text(encoding="utf-8"))["questions"]]
    assert len(ids) == len(set(ids)), sorted(i for i in set(ids) if ids.count(i) > 1)


def test_qa_pairs_jsonl_is_generated_from_every_question_file():
    spec = importlib.util.spec_from_file_location("build_qa_pairs", ROOT / "benchmark/build_qa_pairs.py")
    build = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build)
    files = sorted(p.name for p in (ROOT / "benchmark/questions").glob("questions_*.json"))
    assert sorted(name for name, _ in build.SOURCES) == files  # a new question file must be added to SOURCES
    text = build.render()
    assert build.OUT.read_text(encoding="utf-8").replace("\r\n", "\n") == text, \
        "benchmark/questions/qa_pairs.jsonl is stale: rerun benchmark/build_qa_pairs.py"
    n = sum(len(json.loads((ROOT / "benchmark/questions" / f).read_text(encoding="utf-8"))["questions"]) for f in files)
    assert text.count("\n") == n


def test_baseline_with_fake_llm(con, bench):
    fill_expected(bench, con, overwrite=True)
    q = next(q for q in bench["questions"] if q["id"] == "rank_001")

    def fake_llm(prompt):
        assert "repo_daily_metrics" in prompt and "pypi.downloads" in prompt
        return json.dumps({"behavior": "answer", "sql": q["gold_sql"], "message": ""})

    a = answer(q["question"], con, llm=fake_llm, today=date(2026, 10, 15))
    assert a.error is None and len(a.rows) == 3  # 3 rust-database repos on the synthetic hot list

    report = evaluate({**bench, "questions": [q]}, con, llm=fake_llm)
    assert report["per_category"]["ranking_growth"] == {"correct": 1}


def test_baseline_unsafe_sql_is_wrong_not_crash(con, bench):
    fill_expected(bench, con, overwrite=True)
    q = next(q for q in bench["questions"] if q["id"] == "rank_001")
    def bad(p):
        return json.dumps({"behavior": "answer", "sql": "DROP TABLE repos"})
    report = evaluate({**bench, "questions": [q]}, con, llm=bad)
    assert report["items"][0]["result"] == "wrong" and "UnsafeSQL" in report["items"][0]["error"]


def test_evaluate_writes_the_report_out_file_for_the_pipeline(con, tmp_path, monkeypatch):
    import agent.evaluate as ev
    from agent import __main__ as cli
    bench = {"version": "t", "snapshot_date": "2026-10-15", "questions": [
        {"id": "x", "category": "c", "question": "q", "expected_behavior": "answer", "gold_sql": "SELECT 1 AS n"}]}
    fill_expected(bench, con)
    path = tmp_path / "bench.json"
    path.write_text(json.dumps(bench))
    monkeypatch.setattr(ev.sqlguard, "connect_readonly", lambda *a, **k: con)
    monkeypatch.setattr(ev, "RESULTS", tmp_path / "results")
    out = tmp_path / "artifact" / "report"
    assert cli.main(["evaluate", "--bench", str(path), "--agent", "gold", "--report-out", str(out)]) == 0
    assert json.loads(out.read_text())["items"][0]["result"] == "correct"
