"""Grading for rubric benchmarks (the format of benchmark/questions_ms2_kaijie.json).

Rubric items have a reference answer and grading notes instead of gold SQL:

  expected_behavior  answer | partial | clarify | refuse
  must_address       points a good answer covers
  red_flags          mistakes a good answer avoids
  reference_answer   one paragraph written from the benchmark's own snapshot

evaluate.py scores two things per item:
  behavior  the agent's behavior equals expected_behavior (no LLM needed)
  rubric    with --judge, an LLM grades the answer: share of must_address points covered
            and number of red flags hit. Needs a real LLM (FOMO_LLM=vertex or gemini).
The reference answers come from a different snapshot than ours, so the judge checks
coverage and mistakes, not exact numbers.
"""
from __future__ import annotations

from typing import Callable

from .workflow import parse_json

JUDGE = """TASK: judge
You grade an answer from a data assistant against a rubric. Judge only what the answer says.

Question: {question}
Expected behavior: {expected}
Reference answer (from a different data snapshot, so numbers may differ):
{reference}

Answer to grade (behavior: {behavior}):
{answer}

Must address, in order:
{must}

Red flags, in order:
{flags}

Reply with JSON only:
{{"addressed": [true or false for each must-address point, in order],
  "red_flags": [true or false for each red flag, in order; true = the answer makes this mistake],
  "comment": "<one sentence>"}}
"""


def is_rubric(bench: dict) -> bool:
    """True for reference-answer benchmarks, False for gold-SQL ones (questions_ms2.json)."""
    return any("must_address" in q or "reference_answer" in q for q in bench["questions"])


def _numbered(items: list[str]) -> str:
    return "\n".join(f"{i}. {s}" for i, s in enumerate(items, 1)) or "(none)"


def judge(q: dict, behavior: str, answer_text: str, llm: Callable[[str], str]) -> dict:
    must, flags = q.get("must_address") or [], q.get("red_flags") or []
    prompt = JUDGE.format(question=q["question"], expected=q["expected_behavior"],
                          reference=q.get("reference_answer") or "(none)", behavior=behavior,
                          answer=answer_text or "(empty)", must=_numbered(must), flags=_numbered(flags))
    try:
        out = parse_json(llm(prompt))
    except Exception as e:
        return {"error": f"{type(e).__name__}: {e}"}
    if out is None:
        return {"error": "judge did not return JSON"}
    addressed = [bool(x) for x in (out.get("addressed") or [])][:len(must)]
    hit = [bool(x) for x in (out.get("red_flags") or [])][:len(flags)]
    return {"coverage": round(sum(addressed) / len(must), 3) if must else None,
            "addressed": addressed, "red_flags_hit": sum(hit), "red_flags": hit,
            "comment": out.get("comment", "")}


def summarize(items: list[dict]) -> dict:
    """Per category: mean coverage and total red flags over the judged items, and how many items the judge
    failed to grade. The judge is an LLM call that can fail (quota, outage, no JSON); a failed grading is
    counted, not dropped, so a run with many failures cannot pass for a run on fewer items."""
    out: dict[str, dict] = {}
    for it in items:
        j = it.get("judge")
        if not j:
            continue
        s = out.setdefault(it["category"], {"judged": 0, "failed": 0, "coverage_sum": 0.0, "red_flags": 0})
        if j.get("error"):
            s["failed"] += 1
        elif j.get("coverage") is not None:   # None: the item has no must-address points
            s["judged"] += 1
            s["coverage_sum"] += j["coverage"]
            s["red_flags"] += j["red_flags_hit"]
    return {c: {"judged": s["judged"], "failed": s["failed"],
                "coverage": round(s["coverage_sum"] / s["judged"], 3) if s["judged"] else None,
                "red_flags": s["red_flags"]} for c, s in out.items()}
