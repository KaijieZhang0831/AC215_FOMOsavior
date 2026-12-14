"""Benchmark runner.

  python -m agent evaluate --fill-expected      run gold SQL on the snapshot, write expected_result
  python -m agent evaluate                      score the baseline agent, per category
  python -m agent evaluate --agent workflow     score the full workflow (retrieval, retry, answer step)
  python -m agent evaluate --agent gold         sanity check: gold SQL as the "agent" (answer items -> 100%)
  python -m agent evaluate --bench benchmark/questions/questions_ms2_kaijie.json --agent workflow [--judge]
                                                rubric benchmark, see rubric.py
  ... --split test                              only the questions benchmark/splits/split_v1.json puts in test
  ... --bench benchmark/questions/questions_ms3_multiturn.json --agent workflow --judge
                                                follow-ups: each item's earlier turns are put in the session first
                                                (report on this after fine-tuning: train/validation were tuned on)
  ... --wandb                                   also log the scores to Weights & Biases (tracking.py)
  ... --report-out PATH                         also copy the report there (pipeline step output)
  ... --limit 5                                 smoke run: only the first 5 questions (the report says so)
  ... --max-llm-calls 40                        stop when that many model calls (agent + judge) have been sent
  ... --min-interval 10                         wait at least 10 s between two model calls
A run with a real model is capped without these flags too: 300 calls per run, 5 s between calls and 300
calls per day on this machine (budget.py; FOMO_EVAL_MAX_CALLS, FOMO_EVAL_MIN_INTERVAL_S, FOMO_EVAL_DAILY_CALLS).
With LLM_ANSWER_MODEL set (llm.py), the workflow's answer step uses that model, e.g. a fine-tuned one;
only rubric benchmarks with --judge grade answer text, so compare answer models that way.

Every model call of a run goes through a circuit breaker (circuit.py). When the provider denies access (a
403, e.g. "Request rejected in accordance with our terms of use and policies") the run stops at once: no
further question is sent and the question in progress is not judged. The questions scored so far are kept,
the report's "stopped" says why and lists the questions not run, and the command exits with
EXIT_MODEL_FAILURE instead of 0, which fails the pipeline step. It also exits with that code when the run
finished but no model call succeeded. Timeouts, quota errors and bad replies do not stop a run: the report
counts them by kind ("model_calls") and names them on the item ("model_errors").

Gold-SQL benchmarks (questions_ms2.json) are scored by execution result, not SQL text:
  answer  -> behavior answer (or partial) AND result rows match expected_result
  clarify -> behavior == clarify, OR (accept_stated_definition AND the answer matches
             one interpretation's expected_result)
  refuse  -> behavior == refuse
Row matching ignores column names/order and allows extra columns: a predicted row
matches a gold row if it contains all of the gold row's values. A question's `compare`
rules (COMPARE_KEYS; any other key is an error, so no rule is silently ignored):
  order_matters     rows must come in the gold order
  float_tolerance   e.g. 0.01 -> floats compared to 2 decimals (the default)
  ties              a column of expected_result (or a list): with order_matters, rows tied on
                    it may come in any order among themselves. A tie at a LIMIT cutoff is not
                    visible in the result; whoever verifies the item has to check it.
  required_columns  only these gold columns must appear in the answer; the others are context
  note              free text for people
"""
from __future__ import annotations

import json
import math
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal
from itertools import groupby
from pathlib import Path

from . import budget, rubric, sqlguard, workflow
from .baseline import Answer, answer
from .circuit import CircuitBreaker
from .memory import SessionMemory, Turn
from .llm import answer_model_name, get_answer_llm, get_llm, model_name, models_label, provider_name
from .retrieval import get_retriever

ANSWERING = workflow.ANSWERING

BENCH = Path("benchmark/questions/questions_ms2.json")
RESULTS = Path("benchmark/results")
SPLITS = Path("benchmark/splits/split_v1.json")   # written by src/training (`python -m training split`)
# exit code of a run whose scores are not a result: it stopped early (the provider denied access, or
# --max-llm-calls ran out), or no model call succeeded. `training evaluate` passes it on to the pipeline.
EXIT_MODEL_FAILURE = 3


def select_split(bench: dict, split_file: Path, split: str) -> dict:
    """Keep only the questions the frozen split assigns to `split` (ids it does not list are dropped)."""
    assignments = json.loads(split_file.read_text(encoding="utf-8"))["assignments"]
    return {**bench, "questions": [q for q in bench["questions"] if assignments.get(q["id"]) == split]}


def db_data_version(con) -> str | None:
    try:
        row = con.execute("SELECT corpus_data_version FROM export_meta LIMIT 1").fetchone()
        return row[0] if row else None
    except Exception:  # noqa: BLE001 - databases without export_meta (fake snapshots)
        return None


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


def _match_set(pred: list, gold: list, digits: int) -> bool:
    """Each gold row is covered by a different predicted row, in any order."""
    unused = list(range(len(pred)))
    for g in gold:
        hit = next((i for i in unused if _covers(pred[i], g, digits)), None)
        if hit is None:
            return False
        unused.remove(hit)
    return True


def rows_match(pred: list, gold: list, order_matters: bool = False, digits: int = 2,
               tie_groups: list[int] | None = None) -> bool:
    """tie_groups: with order_matters, the sizes of the consecutive runs of gold rows that tie,
    which may come in any order among themselves (default: every row on its own)."""
    if len(pred) != len(gold):
        return False
    if not order_matters:
        return _match_set(pred, gold, digits)
    pos = 0
    for size in tie_groups or [1] * len(gold):
        if not _match_set(pred[pos:pos + size], gold[pos:pos + size], digits):
            return False
        pos += size
    return True


COMPARE_KEYS = {"order_matters", "float_tolerance", "ties", "required_columns", "note"}


def check_compare(bench: dict) -> None:
    """Fail fast on compare rules the scorer does not implement, instead of ignoring them."""
    bad = [f"{q['id']} {sorted(set(q.get('compare') or {}) - COMPARE_KEYS)}"
           for q in bench["questions"] if set(q.get("compare") or {}) - COMPARE_KEYS]
    if bad:
        raise ValueError(f"unknown compare rules (supported: {', '.join(sorted(COMPARE_KEYS))}): {'; '.join(bad)}")


def _apply_compare(q: dict, gold: list, digits: int) -> tuple[list, list[int] | None]:
    """compare.ties -> tie groups; compare.required_columns -> gold rows cut to those columns."""
    cmp, columns = q.get("compare", {}), q["expected_result"].get("columns", [])

    def index(name: str) -> int:
        if name not in columns:
            raise ValueError(f"{q['id']}: compare names column {name!r}, not in expected_result {columns}")
        return columns.index(name)

    groups = None
    if cmp.get("ties"):
        tied = [index(c) for c in ([cmp["ties"]] if isinstance(cmp["ties"], str) else cmp["ties"])]
        groups = [len(list(run)) for _, run in groupby(gold, key=lambda r: [_norm(r[i], digits) for i in tied])]
    if cmp.get("required_columns"):
        keep = [index(c) for c in cmp["required_columns"]]
        gold = [[r[i] for i in keep] for r in gold]
    return gold, groups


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
        if q.get("accept_stated_definition") and a.behavior in ANSWERING and not a.error:
            golds = [_expected_rows(i.get("expected_result")) for i in q.get("interpretations", [])]
            return any(g is not None and rows_match(a.rows, g) for g in golds)
        return False
    gold = _expected_rows(q.get("expected_result"))
    if gold is None:
        return None
    cmp = q.get("compare", {})
    digits = round(-math.log10(cmp["float_tolerance"])) if "float_tolerance" in cmp else 2
    gold, groups = _apply_compare(q, gold, digits)
    return (a.behavior in ANSWERING and not a.error
            and rows_match(a.rows, gold, cmp.get("order_matters", False), digits, groups))


# ---------- commands ----------

def _jsonable(rows):
    return [[_norm(v, 6) for v in r] for r in rows]


def active(bench: dict) -> list[dict]:
    """The questions to run: a question with a "disabled" reason (e.g. its metric is not
    collected yet) stays in the file but is skipped."""
    return [q for q in bench["questions"] if not q.get("disabled")]


def fill_expected(bench: dict, con, overwrite: bool = False) -> int:
    n = 0
    targets = []
    for q in active(bench):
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


def seeded_memory(q: dict) -> tuple[SessionMemory | None, str | None]:
    """For a multi-turn item (questions_ms3_multiturn.json), a session that already holds its earlier turns as
    the benchmark wrote them, so every agent is graded on the same conversation; None for a single question."""
    if not q.get("history"):
        return None, None
    memory, sid = SessionMemory(), f"bench-{q['id']}"
    for t in q["history"]:
        memory.add(sid, Turn(question=t["question"], behavior=t["behavior"], answer=t["answer"],
                             definition=t.get("definition") or ""))
    return memory, sid


def workflow_agent(q: dict, con, llm, retriever, today: date, guard=None) -> Answer:
    """Run the workflow on one question (a fresh session, or one seeded with a multi-turn item's earlier turns)
    and adapt it for scoring. `guard` (CircuitBreaker.guard) wraps each model function of the run."""
    guard = guard or (lambda fn, role: fn)
    memory, sid = seeded_memory(q)
    answer_llm = get_answer_llm() if llm is None else None
    r = workflow.run(q["question"], con, llm=guard(llm or get_llm(), "plan"), retriever=retriever, today=today,
                     memory=memory, session_id=sid,
                     model=models_label() if llm is None else "custom",
                     answer_llm=guard(answer_llm, "answer") if answer_llm is not None else None)
    rows = [tuple(row) for row in r.table.rows] if r.table else []
    return Answer(r.behavior, r.sql, r.answer, r.table.columns if r.table else [], rows, r.error,
                  definition=r.definition or "")


def evaluate(bench: dict, con, agent: str = "baseline", llm=None, retriever=None, judge_llm=None,
             limit: int | None = None, max_llm_calls: int | None = None,
             breaker: CircuitBreaker | None = None) -> dict:
    """Run every question through `agent` and score it. For rubric benchmarks the
    "result" is the behavior match; pass judge_llm to also grade the answers.
    limit: only the first `limit` questions. max_llm_calls: stop when that many model calls have been sent.
    breaker: the run's circuit breaker when the caller sets its limits itself (main does, from budget.py).
    A run stops early when the provider denies access (module docstring): report["stopped"] is then set and
    report["items"] holds only the questions that were scored before that."""
    is_rubric = rubric.is_rubric(bench)
    if is_rubric and agent == "gold":
        raise ValueError("--agent gold needs a gold-SQL benchmark; rubric benchmarks have no gold_sql")
    if not is_rubric:
        check_compare(bench)
    # gold-SQL benchmarks store "today"; rubric ones store as_of, the last day of data
    today = date.fromisoformat(bench["snapshot_date"]) + timedelta(days=1 if is_rubric else 0)
    breaker = breaker or CircuitBreaker(max_llm_calls)
    judge_fn = breaker.guard(judge_llm, "judge") if judge_llm is not None else None
    baseline_llm = None
    if agent == "baseline":
        if llm is None:
            from .llm import complete as llm   # what baseline.answer itself would call
        baseline_llm = breaker.guard(llm, "baseline")
    questions = active(bench) if limit is None else active(bench)[:limit]
    per_cat = defaultdict(lambda: Counter())
    items = []
    at = None   # the question during which the breaker opened
    for q in questions:
        try:
            if agent == "gold":
                a = gold_agent(q, con)
            elif agent == "workflow":
                a = workflow_agent(q, con, llm, retriever, today, breaker.guard)
            else:
                a = answer(q["question"], con, llm=baseline_llm, today=today)
        except Exception:
            if breaker.stopped is None:
                raise   # as before; only the baseline agent lets a failed model call through
        if breaker.stopped is not None:   # refused while answering this question: not a score, and no judge call
            at = q["id"]
            break
        ok = (a.behavior == q["expected_behavior"]) if is_rubric else score(q, a)
        key = {True: "correct", False: "wrong", None: "unlabeled"}[ok]
        per_cat[q["category"]][key] += 1
        item = {"id": q["id"], "category": q["category"], "expected": q["expected_behavior"],
                "got": a.behavior, "result": key, "sql": a.sql, "error": a.error,
                "message": a.message, "n_rows": len(a.rows)}
        if is_rubric:
            # The agent is told to answer with a stated definition when one reading is clearly most
            # reasonable (prompts.py), but the strict score accepts only a question back on clarify
            # items. The lenient score also accepts an answer that states its definition; the strict
            # score is unchanged. Both are reported (benchmark/audit/README.md, finding 1).
            stated = (q["expected_behavior"] == "clarify" and a.behavior in ANSWERING
                      and not a.error and bool(a.definition.strip()))
            item["result_lenient"] = "correct" if (ok or stated) else key
            item["definition"] = a.definition
        if is_rubric and judge_fn is not None:
            item["judge"] = rubric.judge(q, a.behavior, a.message, judge_fn)
        failed_calls = breaker.drain()
        if failed_calls:   # a model call failed for this question: tells it apart from an ordinary wrong answer
            item["model_errors"] = failed_calls
        items.append(item)
        if breaker.stopped is not None:   # refused at the judge call: the agent's result above stands
            at = q["id"]
            break
    stopped = None
    if breaker.stopped is not None:
        scored = {it["id"] for it in items}
        stopped = {**breaker.stopped, "question_id": at, "completed": len(items),
                   "not_run": [q["id"] for q in questions if q["id"] not in scored]}
    report = {"agent": agent, "run_at": datetime.now().isoformat(timespec="seconds"),
              "benchmark": bench.get("version"), "scoring": "behavior + rubric" if is_rubric else "result rows",
              "per_category": {c: dict(v) for c, v in per_cat.items()}, "items": items,
              "skipped": [{"id": q["id"], "reason": q["disabled"]} for q in bench["questions"] if q.get("disabled")],
              "model_calls": breaker.calls(), "stopped": stopped}
    if limit is not None:
        report["limit"] = limit
    report["over_refusal"] = over_refusal(items)
    if is_rubric:
        report["lenient"] = dict(Counter(it["result_lenient"] for it in items))
    if is_rubric and judge_llm is not None:
        report["rubric"] = rubric.summarize(items)
    return report


def over_refusal(items: list[dict]) -> dict:
    """Answerable questions (expected answer or partial) the agent refused, among those that did not end in an
    error: the planner's largest error in Milestone 3 (benchmark/evaluation/README.md)."""
    answerable = [it for it in items if it["expected"] in ANSWERING and it["got"] != "error"]
    refused = [it["id"] for it in answerable if it["got"] == "refuse"]
    return {"answerable": len(answerable), "refused": len(refused),
            "rate": round(len(refused) / len(answerable), 3) if answerable else None, "ids": refused}


def print_report(report: dict) -> None:
    print(f"\nagent={report['agent']}  benchmark={report.get('benchmark')}  scoring={report.get('scoring')}")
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
    if report.get("lenient"):
        lc, lw = report["lenient"].get("correct", 0), report["lenient"].get("wrong", 0)
        print(f"{'TOTAL (lenient clarify)':<24}{lc:>8}{lw:>7}{'':>11}{(lc / (lc + lw) if lc + lw else 0):>7.0%}")
    over = report.get("over_refusal") or {}
    if over.get("answerable"):
        print(f"{'over-refusal':<24}{over['refused']} of {over['answerable']} answerable questions refused "
              f"({over['rate']:.0%})")
    if report.get("skipped"):
        print(f"skipped {len(report['skipped'])} disabled: " + ", ".join(s["id"] for s in report["skipped"]))
    if report.get("rubric"):
        print(f"\n{'rubric (judged)':<24}{'items':>8}{'coverage':>10}{'passed':>8}{'red flags':>11}{'judge failed':>14}")
        for c, v in report["rubric"].items():
            cov = f"{v['coverage']:.0%}" if v["coverage"] is not None else "-"
            print(f"{c:<24}{v['judged']:>8}{cov:>10}{v.get('passed', 0):>8}{v['red_flags']:>11}{v.get('failed', 0):>14}")
    errors = sum(it.get("got") == "error" for it in report["items"])
    if errors:
        print(f"\n{errors} of {len(report['items'])} questions ended in an agent error (see each item's error)")
    calls = report.get("model_calls") or {}
    if calls.get("sent"):
        failed = ", ".join(f"{n} {kind}" for kind, n in calls["failed"].items())
        print(f"\nmodel calls: {calls['sent']} sent, {calls['succeeded']} succeeded"
              + (f", failed: {failed} (see each item's model_errors)" if failed else ""))
    if report.get("limit") is not None:
        print(f"smoke run: only the first {report['limit']} questions (--limit), not a benchmark score")
    stopped = report.get("stopped")
    if stopped:
        print(f"\nSTOPPED at {stopped['question_id']} ({stopped['step']} call): {stopped['reason']}. "
              f"{stopped['completed']} questions scored, {len(stopped['not_run'])} not run; "
              f"the scores above cover only the scored ones.\n  {stopped['error']}")
    elif model_failure(report):
        print("\nNo model call succeeded: the scores above are not a result.")


def model_failure(report: dict) -> bool:
    """True when the scores are not a result: the run stopped early, or no model call succeeded."""
    calls = report.get("model_calls") or {}
    return bool(report.get("stopped")) or bool(calls.get("sent") and not calls.get("succeeded"))


def main(args) -> int:
    path = Path(args.bench) if getattr(args, "bench", None) else BENCH
    # the benchmark files are UTF-8; without the encoding Windows reads (and writes) them in its code page
    bench = json.loads(path.read_text(encoding="utf-8"))
    if args.fill_expected:
        if rubric.is_rubric(bench):
            print(f"{path} is a rubric benchmark: it has reference answers, not gold SQL to fill in")
            return 1
        con = sqlguard.connect_readonly()
        n = fill_expected(bench, con, overwrite=args.overwrite)
        path.write_text(json.dumps(bench, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"filled {n} expected results -> {path}. Now two people verify each one "
              f"and add their names to verified_by.")
        return 0
    judge_llm = None
    if getattr(args, "judge", False):
        if provider_name() == "fake":
            print("--judge needs a real LLM (FOMO_LLM=vertex or gemini); the fake LLM can't grade")
            return 1
        judge_llm = get_llm()
    split = getattr(args, "split", None)
    if split:
        split_file = Path(getattr(args, "split_file", None) or SPLITS)
        bench = select_split(bench, split_file, split)
        print(f"{split} split of {split_file.name}: {len(bench['questions'])} questions")
    con = sqlguard.connect_readonly()
    retriever = get_retriever() if args.agent == "workflow" else None
    limit = getattr(args, "limit", None)
    # the gold agent calls no model; every other run gets its caps and pacing from budget.py
    limits = None
    if args.agent != "gold" or judge_llm is not None:
        limits = budget.RunLimits.for_run(provider_name(), getattr(args, "max_llm_calls", None),
                                          getattr(args, "min_interval", None), results=RESULTS)
        print(limits.describe())
        if limits.exhausted:
            print(f"Not started: the budget of {limits.daily_cap} model calls per day is used up "
                  f"({limits.used_today} calls today). It resets at 00:00 UTC; FOMO_EVAL_DAILY_CALLS changes it.")
            return EXIT_MODEL_FAILURE
    breaker = CircuitBreaker(limits.max_calls, limits.min_interval_s) if limits else CircuitBreaker()
    try:
        report = evaluate(bench, con, agent=args.agent, retriever=retriever, judge_llm=judge_llm,
                          limit=limit, breaker=breaker)
    finally:   # the calls count against the day even when the run ends with an exception or Ctrl-C
        if limits:
            limits.record(breaker.sent)
    if limits:
        report["run_limits"] = limits.as_dict(breaker.sent)
        if (report["stopped"] or {}).get("reason") == "call_budget" and limits.capped_by_day:
            report["stopped"]["error"] = (f"the budget of {limits.daily_cap} model calls per day is used up "
                                          f"({limits.used_today} were used before this run)")
    report["split"] = split
    RESULTS.mkdir(parents=True, exist_ok=True)
    out = RESULTS / f"{path.stem}_{args.agent}{f'_{split}' if split else ''}_{datetime.now():%Y%m%d_%H%M%S}.json"
    out.write_text(json.dumps(report, indent=2, default=str) + "\n")
    if getattr(args, "report_out", None):   # pipeline step output (Vertex AI stores it as an artifact)
        Path(args.report_out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.report_out).write_text(out.read_text())
    print_report(report)
    print(f"\ndetails: {out}")
    if getattr(args, "wandb", False):
        from .tracking import log_eval
        url = log_eval(report, {"benchmark_file": path.name, "benchmark_version": bench.get("version"),
                                "agent": args.agent, "llm": provider_name(), "model": model_name(),
                                "answer_model": answer_model_name(),
                                "split": split, "judge": judge_llm is not None, "limit": limit,
                                "data_version": db_data_version(con), "report_file": out.name})
        print(f"W&B: {url}")
    # the report is written (and logged) first, so a stopped run keeps what it scored
    return EXIT_MODEL_FAILURE if model_failure(report) else 0
