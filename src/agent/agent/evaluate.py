"""Benchmark runner.

  python -m agent evaluate --fill-expected      run gold SQL on the snapshot, write expected_result
  python -m agent evaluate                      score the baseline agent, per category
  python -m agent evaluate --agent workflow     score the full workflow (retrieval, retry, answer step)
  python -m agent evaluate --agent gold         sanity check: gold SQL as the "agent" (answer items -> 100%)

Scoring is by execution result, not SQL text:
  answer  -> behavior == answer AND result rows match expected_result
  clarify -> behavior == clarify, OR (accept_stated_definition AND the answer matches
             one interpretation's expected_result)
  refuse  -> behavior == refuse
Row matching ignores column names/order and allows extra columns: a predicted row
matches a gold row if it contains all of the gold row's values.
"""
from __future__ import annotations

import json
import math
from collections import Counter, defaultdict
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from . import sqlguard, workflow
from .baseline import Answer, answer
from .llm import get_llm, model_name
from .retrieval import get_retriever

BENCH = Path("benchmark/questions_ms2.json")
RESULTS = Path("benchmark/results")


# ---------- matching ----------

def _norm(v, digits: int = 2):
    if isinstance(v, bool) or v is None:
        return v
    if isinstance(v, (float, Decimal)):
        return round(float(v), digits)
    if isinstance(v, datetime):  # midnight timestamps compare equal to dates (date_trunc returns either)
        return v.date().isoformat() if v.time() == datetime.min.time() else v.isoformat()
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, int):
        return v
    return str(v)


def _covers(pred_row, gold_row, digits) -> bool:
    return not (Counter(_norm(v, digits) for v in gold_row) - Counter(_norm(v, digits) for v in pred_row))


def rows_match(pred: list, gold: list, order_matters: bool = False, digits: int = 2) -> bool:
    if len(pred) != len(gold):
        return False
    if order_matters:
        return all(_covers(p, g, digits) for p, g in zip(pred, gold))
    unused = list(range(len(pred)))
    for g in gold:
        hit = next((i for i in unused if _covers(pred[i], g, digits)), None)
        if hit is None:
            return False
        unused.remove(hit)
    return True


def _expected_rows(exp):
    return None if exp in (None, "TODO") or isinstance(exp, str) else exp["rows"]


def score(q: dict, a: Answer) -> bool | None:
    """True/False, or None if the item has no expected result yet."""
    want = q["expected_behavior"]
    if want == "refuse":
        return a.behavior == "refuse"
    if want == "clarify":
        if a.behavior == "clarify":
            return True
        if q.get("accept_stated_definition") and a.behavior == "answer" and not a.error:
            golds = [_expected_rows(i.get("expected_result")) for i in q.get("interpretations", [])]
            return any(g is not None and rows_match(a.rows, g) for g in golds)
        return False
    gold = _expected_rows(q.get("expected_result"))
    if gold is None:
        return None
    cmp = q.get("compare", {})
    digits = round(-math.log10(cmp["float_tolerance"])) if "float_tolerance" in cmp else 2
    return a.behavior == "answer" and not a.error and rows_match(a.rows, gold, cmp.get("order_matters", False), digits)


# ---------- commands ----------

def _jsonable(rows):
    return [[_norm(v, 6) for v in r] for r in rows]


def fill_expected(bench: dict, con, overwrite: bool = False) -> int:
    n = 0
    targets = []
    for q in bench["questions"]:
        if "gold_sql" in q:
            targets.append(q)
        targets += q.get("interpretations", [])
    for t in targets:
        if t.get("expected_result") not in (None, "TODO") and not overwrite:
            continue
        res = sqlguard.run(con, t["gold_sql"])
        t["expected_result"] = {"columns": res.columns, "rows": _jsonable(res.rows),
                                "filled_at": datetime.now().isoformat(timespec="seconds")}
        n += 1
    return n


def gold_agent(q: dict, con) -> Answer:
    if q["expected_behavior"] != "answer":
        return Answer(q["expected_behavior"])
    res = sqlguard.run(con, q["gold_sql"])
    return Answer("answer", q["gold_sql"], columns=res.columns, rows=res.rows)


def workflow_agent(q: dict, con, llm, retriever, today: date) -> Answer:
    """Run the workflow on one question (fresh session, no memory) and adapt it for scoring."""
    r = workflow.run(q["question"], con, llm=llm or get_llm(), retriever=retriever, today=today,
                     model=model_name() if llm is None else "custom")
    rows = [tuple(row) for row in r.table.rows] if r.table else []
    return Answer(r.behavior, r.sql, r.answer, r.table.columns if r.table else [], rows, r.error)


def evaluate(bench: dict, con, agent: str = "baseline", llm=None, retriever=None) -> dict:
    today = date.fromisoformat(bench["snapshot_date"])
    per_cat = defaultdict(lambda: Counter())
    items = []
    for q in bench["questions"]:
        if agent == "gold":
            a = gold_agent(q, con)
        elif agent == "workflow":
            a = workflow_agent(q, con, llm, retriever, today)
        else:
            a = answer(q["question"], con, llm=llm, today=today)
        ok = score(q, a)
        key = {True: "correct", False: "wrong", None: "unlabeled"}[ok]
        per_cat[q["category"]][key] += 1
        items.append({"id": q["id"], "category": q["category"], "expected": q["expected_behavior"],
                      "got": a.behavior, "result": key, "sql": a.sql, "error": a.error,
                      "message": a.message, "n_rows": len(a.rows)})
    return {"agent": agent, "run_at": datetime.now().isoformat(timespec="seconds"),
            "per_category": {c: dict(v) for c, v in per_cat.items()}, "items": items}


def print_report(report: dict) -> None:
    print(f"\nagent={report['agent']}")
    print(f"{'category':<24}{'correct':>8}{'wrong':>7}{'unlabeled':>11}{'acc':>7}")
    tot = Counter()
    for c, v in report["per_category"].items():
        tot.update(v)
        scored = v.get("correct", 0) + v.get("wrong", 0)
        acc = f"{v.get('correct', 0) / scored:.0%}" if scored else "-"
        print(f"{c:<24}{v.get('correct', 0):>8}{v.get('wrong', 0):>7}{v.get('unlabeled', 0):>11}{acc:>7}")
    scored = tot["correct"] + tot["wrong"]
    print(f"{'TOTAL':<24}{tot['correct']:>8}{tot['wrong']:>7}{tot['unlabeled']:>11}"
          f"{(tot['correct'] / scored if scored else 0):>7.0%}")


def main(args) -> int:
    bench = json.loads(BENCH.read_text())
    if args.fill_expected:
        con = sqlguard.connect_readonly()
        n = fill_expected(bench, con, overwrite=args.overwrite)
        BENCH.write_text(json.dumps(bench, indent=2, ensure_ascii=False) + "\n")
        print(f"filled {n} expected results -> {BENCH}. Now two people verify each one "
              f"and add their names to verified_by.")
        return 0
    con = sqlguard.connect_readonly()
    retriever = get_retriever() if args.agent == "workflow" else None
    report = evaluate(bench, con, agent=args.agent, retriever=retriever)
    RESULTS.mkdir(parents=True, exist_ok=True)
    out = RESULTS / f"{args.agent}_{datetime.now():%Y%m%d_%H%M%S}.json"
    out.write_text(json.dumps(report, indent=2, default=str) + "\n")
    print_report(report)
    print(f"\ndetails: {out}")
    return 0
