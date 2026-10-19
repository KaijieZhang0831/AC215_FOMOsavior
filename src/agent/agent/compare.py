"""Our agent vs plain LLMs on the same questions, plus the agent's latency per step.

  uv run --group compare python -m agent compare [--plain gemini,claude,openai] [--questions FILE]

For each question it runs the agent (real LLM, our snapshot) and asks each plain model the
bare question, told only today's date: what a user gets by pasting it into a chat app.
The report puts the plain answers next to the agent's SQL result, which is the ground
truth for our snapshot, and writes benchmark/results/compare_<time>.{json,md}.

Plain models (each skipped with a note when it has no credentials):
  gemini         same Gemini model as the agent (GCP_PROJECT + ADC, or GEMINI_API_KEY)
  gemini_search  the same model with Google Search grounding (web access; search is billed per request)
  claude  ANTHROPIC_API_KEY, else Claude on Vertex AI in GCP_PROJECT; CLAUDE_MODEL (default claude-opus-5-5)
  openai  OPENAI_API_KEY; OPENAI_MODEL (default gpt-5)
"""
from __future__ import annotations

import json
import os
import time
from contextlib import closing
from datetime import date, datetime
from pathlib import Path

from . import llm as llm_mod, sqlguard, workflow
from .retrieval import get_retriever

RESULTS = Path("benchmark/results")
STEPS = ["retrieve", "schema", "plan", "retry", "query", "answer"]

# Answerable from one fresh snapshot (repo state, recent events, PyPI history), plus one
# data-break question and one vague one, where a plain model has no way to know the facts.
QUESTIONS = [
    "How many GitHub stars does astral-sh/uv have right now?",
    "Which had the most PyPI downloads in the last 30 days: uv, poetry or pdm? Give the numbers.",
    "Which Rust database projects published a GitHub release in the past 30 days?",
    "How many pull requests were merged into astral-sh/uv in the past 7 days?",
    "Did Poetry's PyPI downloads drop from July to September 2026?",
    "What's the most popular Python package manager?",
]


def _plain_prompt(question: str, today: date) -> str:
    return f"Today is {today.isoformat()}. {question}"


def plain_gemini(prompt: str) -> str:
    return llm_mod.complete(prompt, json_mode=False)


def gemini_search(prompt: str) -> str:
    """The same Gemini model with Google Search grounding: what a user gets from Gemini with web access."""
    from google.genai import types

    client = llm_mod._client("gemini" if llm_mod.provider_name() == "gemini" else "vertex")
    resp = client.models.generate_content(
        model=llm_mod.model_name(), contents=prompt,
        config=types.GenerateContentConfig(tools=[types.Tool(google_search=types.GoogleSearch())]))
    return resp.text or ""


def plain_claude(prompt: str) -> str:
    import anthropic

    model = os.environ.get("CLAUDE_MODEL") or "claude-opus-5-5"
    if os.environ.get("ANTHROPIC_API_KEY"):
        client = anthropic.Anthropic()
    else:
        client = anthropic.AnthropicVertex(project_id=os.environ["GCP_PROJECT"],
                                           region=os.environ.get("GCP_LOCATION") or "global")
    resp = client.messages.create(model=model, max_tokens=16000,
                                  messages=[{"role": "user", "content": prompt}])
    if resp.stop_reason == "refusal":
        return f"[refused: {resp.stop_details}]"
    return "".join(b.text for b in resp.content if b.type == "text")


def plain_openai(prompt: str) -> str:
    from openai import OpenAI

    resp = OpenAI().chat.completions.create(model=os.environ.get("OPENAI_MODEL") or "gpt-5",
                                            messages=[{"role": "user", "content": prompt}])
    return resp.choices[0].message.content or ""


PLAIN = {"gemini": plain_gemini, "gemini_search": gemini_search, "claude": plain_claude, "openai": plain_openai}


def run_compare(questions: list[str], plain: list[str], today: date) -> dict:
    agent_llm, retriever = llm_mod.get_llm(), get_retriever()
    items = []
    for q in questions:
        with closing(sqlguard.connect_readonly(sqlguard.DB_PATH)) as con:
            r = workflow.run(q, con, llm=agent_llm, retriever=retriever, today=today,
                             model=llm_mod.model_name())
        item = {"question": q,
                "agent": {"behavior": r.behavior, "answer": r.answer, "definition": r.definition,
                          "sql": r.sql, "columns": r.table.columns if r.table else [],
                          "rows": r.table.rows[:20] if r.table else [], "error": r.error,
                          "latency_ms": r.trace.latency_ms, "steps_ms": r.trace.steps_ms},
                "plain": {}}
        for name in plain:
            t0 = time.monotonic()
            try:
                text, err = PLAIN[name](_plain_prompt(q, today)), None
            except Exception as e:  # missing key, quota, network: note it and go on
                text, err = "", f"{type(e).__name__}: {str(e)[:200]}"
            item["plain"][name] = {"answer": text, "error": err,
                                   "latency_ms": int((time.monotonic() - t0) * 1000)}
        items.append(item)
        print(f"done: {q}")
    return {"run_at": datetime.now().isoformat(timespec="seconds"), "today": today.isoformat(),
            "agent_model": llm_mod.model_name(), "retriever": retriever.name if retriever else "none",
            "db": str(sqlguard.DB_PATH), "items": items}


def latency_table(report: dict) -> str:
    rows = [it["agent"] for it in report["items"]]
    head = "| question | total | " + " | ".join(STEPS) + " |\n|---|" + "---:|" * (len(STEPS) + 1)
    lines = [head]
    for it, a in zip(report["items"], rows):
        cells = [str(a["steps_ms"].get(s, "")) for s in STEPS]
        lines.append(f"| {it['question'][:48]} | {a['latency_ms']} | " + " | ".join(cells) + " |")
    n = len(rows) or 1
    avg = [str(round(sum(a["steps_ms"].get(s, 0) for a in rows) / n)) for s in STEPS]
    lines.append(f"| **mean** | {round(sum(a['latency_ms'] for a in rows) / n)} | " + " | ".join(avg) + " |")
    return "\n".join(lines)


def markdown(report: dict) -> str:
    out = [f"# Agent vs plain LLMs ({report['run_at']})",
           f"Agent: {report['agent_model']}, retriever {report['retriever']}, database {report['db']}. "
           f"Plain models get the bare question and today's date ({report['today']}).",
           "", "## Agent latency per step (ms)", "", latency_table(report)]
    for it in report["items"]:
        a = it["agent"]
        out += ["", f"## {it['question']}", "",
                f"**Agent** ({a['behavior']}, {a['latency_ms']} ms): {a['answer']}"]
        if a["sql"]:
            out += ["", f"SQL: `{a['sql']}`", "", f"Result: {a['columns']} {a['rows'][:10]}"]
        for name, p in it["plain"].items():
            body = p["answer"].strip().replace("\n", " ") if not p["error"] else f"(not run: {p['error']})"
            out += ["", f"**Plain {name}** ({p['latency_ms']} ms): {body}"]
    return "\n".join(out) + "\n"


def main(args) -> int:
    questions = json.loads(Path(args.questions).read_text()) if args.questions else QUESTIONS
    plain = [p for p in (args.plain or "gemini,claude,openai").split(",") if p]
    unknown = set(plain) - set(PLAIN)
    if unknown:
        print(f"unknown plain models: {sorted(unknown)} ({', '.join(PLAIN)})")
        return 1
    report = run_compare(questions, plain, workflow.today_from_env() or date.today())
    RESULTS.mkdir(parents=True, exist_ok=True)
    stem = RESULTS / f"compare_{datetime.now():%Y%m%d_%H%M%S}"
    stem.with_suffix(".json").write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str) + "\n")
    stem.with_suffix(".md").write_text(markdown(report))
    print("\n" + latency_table(report) + f"\n\nreport: {stem}.md")
    return 0
