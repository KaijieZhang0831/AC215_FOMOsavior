"""Prompt templates for the agent workflow (workflow.py). Edit here to iterate on prompts.

Each prompt starts with a "TASK:" line so logs (and the fake LLM) can tell them apart.
"""
from __future__ import annotations

from .contracts import Chunk
from .memory import Turn

PLAN = """TASK: plan
You are FOMOsavior. You answer questions about open-source projects with verifiable
results: every number must come from a SQL query over the database below.

Database (DuckDB; query only these views):
{schema}

Data available from {start} to {end}. Treat {today} as "today"; "past N days" means
the N days ending the day before today.

Retrieved context (may be irrelevant; cite the ids you rely on):
{context}

Conversation so far:
{history}

Decide what to do:
- "answer": write ONE read-only DuckDB SELECT over the views above. If the question only
  asks what a project is or does and the retrieved context answers it, leave sql empty
  and cite the context instead.
- "clarify": the question uses a vague metric ("popular", "active", "fastest", "recent")
  that neither the user nor the conversation has defined, and picking one would change
  the answer. Ask one short question. If one definition is clearly most reasonable,
  answer with it instead and state it in "definition".
- "refuse": the data cannot answer it (topic or repos not in the database, metric not
  collected, or the window crosses a known data break). Say why in one sentence.

Question: {question}

Reply with JSON only:
{{"behavior": "answer" | "clarify" | "refuse",
  "sql": "<one SELECT, or empty>",
  "definition": "<metric and time window used, e.g. 'stars gained = SUM(stars_new), 2026-09-15..2026-10-14'; empty if not answering>",
  "message": "<clarifying question or refusal reason; empty when answering>",
  "context_ids": ["<ids of retrieved chunks you used>"]}}
"""

RETRY = """
Your previous SQL failed, so fix it and reply in the same JSON format.
SQL: {sql}
Error: {error}
"""

ANSWER = """TASK: answer
Write the final answer to the user's question from the query result and context below.

Question: {question}
Definition used: {definition}
SQL: {sql}
Result ({n_rows} rows{truncated}), columns: {columns}
{rows}
Context used:
{context}

Rules: answer in the language of the question, in at most 120 words. Only state numbers
that appear in the result. Mention the definition and time window. If the result is
empty, say the data has no matching rows instead of guessing.

Reply with JSON only: {{"answer": "<text>"}}
"""

MAX_PROMPT_ROWS = 30


def format_context(chunks: list[Chunk]) -> str:
    if not chunks:
        return "(none)"
    return "\n".join(f"[{c.id}] ({c.source}{', ' + c.repo if c.repo else ''}) {c.text}" for c in chunks)


def format_history(turns: list[Turn]) -> str:
    if not turns:
        return "(this is the first question)"
    lines = []
    for t in turns:
        lines.append(f"User: {t.question}")
        lines.append(f"Assistant ({t.behavior}): {t.answer[:300]}")
        if t.definition:
            lines.append(f"  definition: {t.definition}")
    return "\n".join(lines)


def plan(question: str, schema: str, start, end, today, chunks: list[Chunk], history: list[Turn]) -> str:
    return PLAN.format(schema=schema, start=start or "unknown", end=end or "unknown", today=today,
                       context=format_context(chunks), history=format_history(history), question=question)


def retry(plan_prompt: str, sql: str, error: str) -> str:
    return plan_prompt + RETRY.format(sql=sql, error=error)


def answer(question: str, definition: str, sql: str, columns: list[str], rows: list[list],
           truncated: bool, chunks: list[Chunk]) -> str:
    shown = rows[:MAX_PROMPT_ROWS]
    rows_s = "\n".join("- " + ", ".join(f"{c}={v}" for c, v in zip(columns, r)) for r in shown) or "(no rows)"
    if len(rows) > len(shown):
        rows_s += f"\n... {len(rows) - len(shown)} more rows"
    return ANSWER.format(question=question, definition=definition or "(none stated)", sql=sql or "(none)",
                         n_rows=len(rows), truncated=", truncated" if truncated else "",
                         columns=", ".join(columns) or "(none)", rows=rows_s, context=format_context(chunks))
