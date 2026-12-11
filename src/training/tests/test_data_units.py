"""Evidence freezing, the split file and the v1 trajectory examples; offline, on a tiny DuckDB snapshot in tmp_path."""
import hashlib
import json
from datetime import date, datetime
from decimal import Decimal

import duckdb

from training import evidence as evd
from training import split as sp
from training.build_sft import check, norm, trajectory_examples


def _snapshot(folder):
    """fomo.duckdb with one metrics table and docs.duckdb with one document, like the frozen snapshot."""
    folder.mkdir()
    con = duckdb.connect(str(folder / "fomo.duckdb"))
    con.execute("CREATE TABLE t (repo_name VARCHAR, n INTEGER, day DATE)")
    con.execute("INSERT INTO t VALUES ('a/one', 5, DATE '2026-10-01'), ('b/two', 2, DATE '2026-10-02')")
    con.close()
    con = duckdb.connect(str(folder / "docs.duckdb"))
    con.execute("CREATE TABLE docs (doc_id VARCHAR, doc_type VARCHAR, repo_name VARCHAR, title VARCHAR, text VARCHAR)")
    con.execute("INSERT INTO docs VALUES ('gh_readme:1', 'readme', 'a/one', 'README', ?)", ["x" * (evd.DOC_CHARS + 10)])
    con.close()
    return folder


SQL = "SELECT repo_name, n, day FROM t WHERE day <= getvariable('as_of') ORDER BY n DESC"
ROWS = [["a/one", 5, "2026-10-01"], ["b/two", 2, "2026-10-02"]]
BENCH = {"version": "v3", "data_version": "dv1", "snapshot_date": "2026-10-28", "questions": [
    {"id": "q1", "expected_behavior": "answer", "evidence_sql": [SQL],
     "evidence_result_sha": [evd.result_sha(["repo_name", "n", "day"], ROWS)], "evidence_docs": ["gh_readme:1", "gone"]},
    {"id": "q2", "expected_behavior": "partial", "evidence_sql": [SQL], "evidence_result_sha": ["0" * 16]},
    {"id": "q3", "expected_behavior": "clarify", "evidence_sql": [SQL]}]}


def test_each_benchmark_file_has_its_own_results_file():
    assert evd.out_for("benchmark/questions/questions_ms3.json") == evd.OUT
    assert evd.out_for("questions_ms3_multiturn.json") == "benchmark/query_results/ms3_multiturn_query_results.json"
    assert evd.out_for("x/questions_new.json") == "benchmark/query_results/new_query_results.json"


def test_plain_turns_dates_and_decimals_into_json_values():
    assert evd.plain(date(2026, 10, 28)) == "2026-10-28"
    assert evd.plain(datetime(2026, 10, 28, 1, 2, 3)) == "2026-10-28T01:02:03"
    assert evd.plain(Decimal("1.5")) == 1.5 and isinstance(evd.plain(Decimal("1.5")), float)
    assert evd.plain("a") == "a" and evd.plain(3) == 3


def test_result_sha_is_the_short_sha256_of_columns_and_rows():
    sha = evd.result_sha(["n"], [[1]])
    assert sha == hashlib.sha256(json.dumps([["n"], [[1]]]).encode()).hexdigest()[:16]
    assert evd.result_sha(["n"], [[2]]) != sha


def test_connect_opens_the_snapshot_read_only_with_the_docs_and_the_as_of_date(tmp_path):
    con = evd.connect(_snapshot(tmp_path / "snap"), "2026-10-01")
    try:
        assert con.execute(SQL).fetchall() == [("a/one", 5, date(2026, 10, 1))]
        assert con.execute("SELECT count(*) FROM d.docs").fetchone() == (1,)
    finally:
        con.close()


def test_collect_checks_every_result_against_the_benchmark_hash(tmp_path):
    con = evd.connect(_snapshot(tmp_path / "snap"), BENCH["snapshot_date"])
    try:
        data = evd.collect(BENCH, con)
    finally:
        con.close()
    assert set(data["items"]) == {"q1", "q2"}   # clarify never reaches the answer step
    q1 = data["items"]["q1"]
    assert q1["queries"][0] == {"sql": SQL, "columns": ["repo_name", "n", "day"], "rows": ROWS, "n_rows": 2,
                                "sha_ok": True}
    assert [d["doc_id"] for d in q1["docs"]] == ["gh_readme:1"] and len(q1["docs"][0]["text"]) == evd.DOC_CHARS
    assert data["mismatched"] == ["q2 sql 0"] and data["items"]["q2"]["queries"][0]["sha_ok"] is False
    assert (data["benchmark"], data["data_version"], data["as_of"]) == ("v3", "dv1", "2026-10-28")


def test_write_stores_the_results_as_one_json_line(tmp_path):
    bench = tmp_path / "questions_ms3.json"
    bench.write_text(json.dumps(BENCH), encoding="utf-8")
    out = tmp_path / "out/results.json"
    data = evd.write(bench, _snapshot(tmp_path / "snap"), out)
    text = out.read_text(encoding="utf-8")
    assert text.count("\n") == 1 and json.loads(text) == data and data["mismatched"] == ["q2 sql 0"]


def test_split_write_freezes_the_assignment_to_a_file(tmp_path):
    record = tmp_path / "questions"
    record.mkdir()
    (record / "questions_ms2.json").write_text(json.dumps({"questions": [{"id": "t1"}]}), encoding="utf-8")
    (record / "questions_ms3.json").write_text(json.dumps({"questions": [
        {"id": "k1", "evidence_sql": ["... repo_name = 'a/one'"]}]}), encoding="utf-8")
    out = tmp_path / "splits/split.json"
    split = sp.write(record, out)
    assert json.loads(out.read_text(encoding="utf-8")) == split
    assert split["assignments"]["t1"] == "test" and split["groups"]["k1"] == "repo:a/one"
    assert split["assignments"]["k1"] == sp.bucket("repo:a/one") and sum(split["counts"].values()) == 2


def test_trajectories_become_function_calling_examples_and_test_items_stay_out():
    def traj(qid, user, messages=()):
        return {"qid": qid, "decision": "answer",
                "messages": [{"role": "system", "content": "sys"}, {"role": "user", "content": user}, *messages]}

    steps = [{"role": "assistant", "content": "looking", "tool_calls": [{"name": "sql", "arguments": {"q": "1"}}]},
             {"role": "tool", "name": "sql", "content": '{"rows": [1]}'},
             {"role": "assistant", "tool_calls": [{"name": "docs"}]},
             {"role": "tool", "content": "not json"},
             {"role": "assistant", "tool_calls": [{"name": "list"}]},
             {"role": "tool", "name": "list", "content": "[1, 2]"},
             {"role": "assistant", "content": "done"}]
    rows = [traj(1, "in test by id"), traj(2, "Same text as a test question?"), traj(3, "a train question", steps)]
    split = {"assignments": {"kz_1": "test"}}
    out = list(trajectory_examples(rows, split, {norm("same text as a test question")}))
    assert [(o[0], o[1], o[2] is None) for o in out] == [(1, "test", True), (2, "test", True), (3, "train", False)]
    ex = out[2][2]
    check(ex)
    assert ex["systemInstruction"]["parts"] == [{"text": "sys"}] and out[2][3] == "answer"
    assert [c["role"] for c in ex["contents"]] == ["user", "model", "user", "model", "user", "model", "user", "model"]
    assert ex["contents"][1]["parts"] == [{"text": "looking"}, {"functionCall": {"name": "sql", "args": {"q": "1"}}}]
    assert ex["contents"][2]["parts"] == [{"functionResponse": {"name": "sql", "response": {"rows": [1]}}}]
    assert ex["contents"][3]["parts"] == [{"functionCall": {"name": "docs", "args": {}}}]
    assert ex["contents"][4]["parts"] == [{"functionResponse": {"name": "tool", "response": {"content": "not json"}}}]
    assert ex["contents"][6]["parts"] == [{"functionResponse": {"name": "list", "response": {"content": [1, 2]}}}]
