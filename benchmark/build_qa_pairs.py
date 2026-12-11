"""Build benchmark/questions/qa_pairs.jsonl: every question of every benchmark set, one JSON object per line.

The question files (benchmark/questions/questions_*.json, moved there on 2026-10-23) are the source of truth and
qa_pairs.jsonl is generated from them, so edit the question files and rerun this instead of editing
qa_pairs.jsonl by hand. Standard library only:

    docker compose run --rm --entrypoint python agent benchmark/build_qa_pairs.py           # rewrite
    docker compose run --rm --entrypoint python agent benchmark/build_qa_pairs.py --check   # exit 1 if stale

The first ten fields are the ones qa_pairs.jsonl has always had; the rest carry what each format is
scored with, so nothing a scorer needs is lost in the merge:

  id, contributor, source_file, category, question, expected_behavior
  answer        gold expected_result once filled (not "TODO"), the rubric reference_answer, or the
                RAG set's expected_result; null while unfilled
  answer_sql    gold_sql (gold-SQL sets only)
  answer_note   the clarify ambiguity or the refusal reason + offered alternative (gold-SQL sets)
  verified      true once two team members have signed verified_by
  scoring       result_rows (gold SQL) | rubric (behavior + LLM judge) | retrieval (Hit@k)
  disabled      why evaluate skips the question (data not collected yet), else null
  snapshot_date the source file's snapshot_date
  metric_definition, must_address, red_flags, window, evidence_sql, expected_evidence, verified_by
                copied from the source item (null when the item has none)
  follow_up_of, interpretations, compare, expected_result, history, mt_pattern
                appended only when the source item has them, with the value copied as is (an
                expected_result of "TODO" stays "TODO"); scoring is unchanged
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
RECORD = HERE / "questions"
OUT = RECORD / "qa_pairs.jsonl"
SOURCES = [  # (file in benchmark/questions/, contributor), in output order
    ("questions_ms2.json", "Zihan (Nick) Su"),
    ("questions_ms2_zun.json", "Zun Cao"),
    ("questions_ms2_kaijie.json", "Kaijie Zhang"),
    ("questions_ms2_ivy.json", "Yixuan (Ivy) Xin"),
    ("questions_monica_rag.json", "Monica Liu"),
    ("questions_ms3.json", "Kaijie Zhang (kaijie-cc)"),   # agent-written, reviewed; see the file's status
    ("questions_ms3_multiturn.json", "Kaijie Zhang (kaijie-cc)"),   # follow-ups; each row carries its history
]
COPIED = ["metric_definition", "must_address", "red_flags", "window", "evidence_sql", "expected_evidence"]
OPTIONAL = ["follow_up_of", "interpretations", "compare", "expected_result",
            "history", "mt_pattern"]  # only when the item has them


def scoring(q: dict) -> str:
    if "expected_evidence" in q:
        return "retrieval"
    if "must_address" in q or "reference_answer" in q:
        return "rubric"
    return "result_rows"


def answer(q: dict):
    if q.get("reference_answer"):
        return q["reference_answer"]
    result = q.get("expected_result")
    return None if result in (None, "TODO") else result


def answer_note(q: dict) -> str | None:
    if q.get("ambiguity"):
        return f"clarify: {q['ambiguity']}"
    if q.get("refusal_reason"):
        offer = f"; offer: {q['acceptable_alternative']}" if q.get("acceptable_alternative") else ""
        return f"refuse: {q['refusal_reason']}{offer}"
    return None


def rows() -> list[dict]:
    out = []
    for name, contributor in SOURCES:
        if not (RECORD / name).exists():   # e.g. the multi-turn set before it is merged
            continue
        bench = json.loads((RECORD / name).read_text(encoding="utf-8"))
        for q in bench["questions"]:
            verified_by = q.get("verified_by") or []
            row = {"id": q["id"], "contributor": contributor, "source_file": f"benchmark/questions/{name}",
                   "category": q["category"], "question": q["question"],
                   "expected_behavior": q["expected_behavior"], "answer": answer(q),
                   "answer_sql": q.get("gold_sql"), "answer_note": answer_note(q),
                   "verified": len(verified_by) >= 2,
                   "scoring": scoring(q), "disabled": q.get("disabled"),
                   "snapshot_date": bench.get("snapshot_date")}
            row.update({k: q.get(k) for k in COPIED})
            row["verified_by"] = verified_by
            row.update({k: q[k] for k in OPTIONAL if k in q})
            out.append(row)
    ids = [r["id"] for r in out]
    dupes = sorted({i for i in ids if ids.count(i) > 1})
    if dupes:
        raise SystemExit(f"duplicate question ids across benchmark files: {dupes}")
    return out


def render() -> str:
    return "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows())


if __name__ == "__main__":
    text = render()
    if "--check" in sys.argv:
        current = OUT.read_text(encoding="utf-8").replace("\r\n", "\n") if OUT.exists() else ""
        if current != text:
            print(f"{OUT.name} is out of date: run benchmark/build_qa_pairs.py")
            sys.exit(1)
        print(f"{OUT.name} is up to date ({text.count(chr(10))} questions)")
    else:
        OUT.write_text(text, encoding="utf-8", newline="\n")
        print(f"wrote {OUT.name}: {text.count(chr(10))} questions from {len(SOURCES)} files")
