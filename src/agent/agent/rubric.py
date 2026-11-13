"""Grading for rubric benchmarks (the format of benchmark/questions_ms2_kaijie.json).

Rubric items have a reference answer and grading notes instead of gold SQL:

  expected_behavior  answer | partial | clarify | refuse
  must_address       points a good answer covers
  red_flags          mistakes a good answer avoids
  reference_answer   one paragraph written from the benchmark's own snapshot

evaluate.py scores two things per item:
  behavior  the agent's behavior equals expected_behavior (no LLM needed)
  rubric    with --judge, an LLM grades the answer: share of must_address points covered
            (a point made in part counts half) and number of red flags hit. An item passes when
            coverage >= PASS_COVERAGE and it hits no red flag. Needs a real LLM (FOMO_LLM=vertex or gemini).
The reference answers come from a different snapshot than ours, so the judge checks
coverage and mistakes, not exact numbers.

The grading is lenient on purpose: the answer step allows about 120 words (prompts.ANSWER), while the
rubric points of the agent-written benchmark carry many numbers and most reference answers are longer
than that. So a point counts when its main claim is there, in any words and with rounded numbers.
"""
from __future__ import annotations

from typing import Callable

from .content_filter import clean_names
from .workflow import parse_json

PASS_COVERAGE = 0.6

JUDGE = """TASK: judge
You grade an answer from a data assistant against a rubric. Judge only what the answer says, and grade
generously: the answer is limited to about 120 words, so it cannot repeat every number in the rubric.

{conversation}Question: {question}
Expected behavior: {expected}
Reference answer (from a different data snapshot, so numbers may differ):
{reference}

Answer to grade (behavior: {behavior}):
{answer}

Must address, in order:
{must}

Red flags, in order:
{flags}

For each must-address point:
- "yes": the answer makes the point's main claim, in any words, with rounded numbers ("about 6,000"
  for 6,009) or with only the most important of several numbers
- "partial": the answer touches the point but misses its main claim or gets part of it wrong
- "no": the answer does not make the point
A red flag counts only if the answer clearly makes that mistake; leaving something out is not a red flag.

Reply with JSON only:
{{"addressed": ["yes" | "partial" | "no" for each must-address point, in order],
  "red_flags": [true or false for each red flag, in order; true = the answer makes this mistake],
  "comment": "<one sentence>"}}
"""


def is_rubric(bench: dict) -> bool:
    """True for reference-answer benchmarks, False for gold-SQL ones (questions_ms2.json)."""
    return any("must_address" in q or "reference_answer" in q for q in bench["questions"])


def _credit(x) -> float:
    """One must-address grade: "yes" (or true) 1, "partial" 0.5, anything else 0."""
    if isinstance(x, str):
        return {"yes": 1.0, "true": 1.0, "partial": 0.5}.get(x.strip().lower(), 0.0)
    return 1.0 if x is True else 0.0


def _numbered(items: list[str]) -> str:
    return "\n".join(f"{i}. {s}" for i, s in enumerate(items, 1)) or "(none)"


def judge(q: dict, behavior: str, answer_text: str, llm: Callable[[str], str]) -> dict:
    # the rubric names projects too (a reference answer can name a blocked repo): same filter as the agent's prompts
    must = [clean_names(s) for s in q.get("must_address") or []]
    flags = [clean_names(s) for s in q.get("red_flags") or []]
    conversation = "".join(f"Earlier, the user asked: {clean_names(t['question'])}\n"
                           f"The assistant ({t['behavior']}) answered: {clean_names(t['answer'])}\n"
                           for t in q.get("history") or [])
    if conversation:
        conversation = ("This is a follow-up in a conversation; grade the answer to the last question only.\n"
                        + conversation)
    prompt = JUDGE.format(conversation=conversation, question=clean_names(q["question"]),
                          expected=q["expected_behavior"],
                          reference=clean_names(q.get("reference_answer") or "(none)"), behavior=behavior,
                          answer=clean_names(answer_text or "(empty)"), must=_numbered(must), flags=_numbered(flags))
    try:
        out = parse_json(llm(prompt))
    except Exception as e:
        return {"error": f"{type(e).__name__}: {e}"}
    if out is None:
        return {"error": "judge did not return JSON"}
    addressed = [_credit(x) for x in (out.get("addressed") or [])][:len(must)]
    hit = [x is True or (isinstance(x, str) and x.strip().lower() in ("true", "yes"))
           for x in (out.get("red_flags") or [])][:len(flags)]
    coverage = round(sum(addressed) / len(must), 3) if must else None
    return {"coverage": coverage, "addressed": addressed, "red_flags_hit": sum(hit), "red_flags": hit,
            "passed": coverage is not None and coverage >= PASS_COVERAGE and not any(hit),
            "comment": out.get("comment", "")}


def summarize(items: list[dict]) -> dict:
    """Per category: mean coverage, items passed and total red flags over the judged items, and how many items the judge
    failed to grade. The judge is an LLM call that can fail (quota, outage, no JSON); a failed grading is
    counted, not dropped, so a run with many failures cannot pass for a run on fewer items."""
    out: dict[str, dict] = {}
    for it in items:
        j = it.get("judge")
        if not j:
            continue
        s = out.setdefault(it["category"], {"judged": 0, "failed": 0, "coverage_sum": 0.0, "red_flags": 0, "passed": 0})
        if j.get("error"):
            s["failed"] += 1
        elif j.get("coverage") is not None:   # None: the item has no must-address points
            s["judged"] += 1
            s["coverage_sum"] += j["coverage"]
            s["red_flags"] += j["red_flags_hit"]
            s["passed"] += bool(j.get("passed", j["coverage"] >= PASS_COVERAGE and not j["red_flags_hit"]))
    return {c: {"judged": s["judged"], "failed": s["failed"],
                "coverage": round(s["coverage_sum"] / s["judged"], 3) if s["judged"] else None,
                "red_flags": s["red_flags"], "passed": s["passed"]} for c, s in out.items()}
