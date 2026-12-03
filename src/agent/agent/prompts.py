"""Prompt templates for the agent workflow (workflow.py). Edit here to iterate on prompts.

Each prompt starts with a "TASK:" line so logs (and the fake LLM) can tell them apart.
"""
from __future__ import annotations

from .content_filter import clean_names, clean_row, clean_text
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
- "answer": write ONE read-only DuckDB SELECT over the views above. Answer "what is hot /
  trending / gained the most stars recently" questions from repo_trends as its notes say,
  and state its measured_at date in "definition". If the retrieved context answers the
  question by itself (what a project is or does, what a release changed, a license or
  requirement stated in release notes or a README), leave sql empty and cite the context
  ids in "context_ids". When the data has a standard definition for what is asked, answer
  with it ("answer", not "partial") and state it in "definition": e.g. "is it still
  active / alive / maintained?" means recent releases and pushes; a caveat about what
  the data does not show goes in the answer, it does not make the answer partial.
- "partial": the data answers only part of the question (e.g. it measures GitHub
  activity, not real-world usage). Answer that part as above and put what the data
  cannot tell in "message". Also use "partial", not "refuse", when the views or the
  retrieved context give a related signal (e.g. recent releases and pushes for "do the
  maintainers still answer issues?", or the latest push and release counts when commits are asked
  for), or when the context answers one of several things asked (e.g. what two
  projects are, but not their licenses): give that and say what is missing.
- "clarify": the question uses a vague metric ("popular", "active", "fastest", "recent")
  or names something ambiguously ("the new one"), and picking one reading would change
  the answer. Ask one short question. If one definition is clearly most reasonable,
  answer with it instead and state it in "definition".
- "refuse": only when neither a SQL query over the views nor the retrieved context can
  answer it (topic or repos not in the data, metric not collected, a prediction, or a
  window that crosses a known data break). Something missing from the schema is not a
  reason to refuse if a retrieved release note or README answers it. If you can name a
  closer thing the views can show, that is not a refusal: answer it as "partial".
  Otherwise say why in one sentence.

Question: {question}

Reply with JSON only:
{{"behavior": "answer" | "partial" | "clarify" | "refuse",
  "sql": "<one SELECT, or empty>",
  "definition": "<metric and time window used, e.g. 'stars gained = SUM(stars_new), 2026-09-15..2026-10-14'; empty if not answering>",
  "message": "<clarifying question, refusal reason, or for partial what the data cannot tell; empty when answering>",
  "context_ids": ["<ids of retrieved chunks you used>"]}}
"""

RETRY = """
Your previous SQL failed, so fix it and reply in the same JSON format.
SQL: {sql}
Error: {error}
"""

RECHECK = """
You chose "refuse", but the retrieved context above includes documents of the project(s)
the question names: {ids}. Read them again. If they, or a query over the views, answer the
question or part of it, reply with "answer" or "partial" and cite the ids you use;
otherwise reply "refuse" again. Reply in the same JSON format.
Your previous reply: {previous}
"""

ANSWER = """TASK: answer
Write the final answer to the user's question from the query result and context below.
{history}
Question: {question}
Definition used: {definition}
SQL: {sql}
Result ({n_rows} rows{truncated}), columns: {columns}
{rows}
Context used:
{context}
{limits}
Rules: answer in the language of the question, in at most 120 words, for a reader with
no background. Explain a project in a few plain words only if the result or the context
above says what it is (e.g. a description column); otherwise just name it, never guess. Only state numbers that appear in the
result or the context, and keep them exact; write counts with thousands separators
(e.g. 132,331,335, not 132331335). If a query ran: mention the definition and time
window, and if it returned no rows, say the data has no matching rows instead of
guessing. If no query ran: answer from the context and say what it comes from (e.g. the
project's README or release notes).

Reply with JSON only: {{"answer": "<text>"}}
"""

MAX_PROMPT_ROWS = 30


def format_context(chunks: list[Chunk]) -> str:
    """The retrieved chunks, each through the content filter (content_filter.py)."""
    if not chunks:
        return "(none)"
    return "\n".join(f"[{clean_names(c.id)}] ({c.source}{', ' + clean_names(c.repo) if c.repo else ''}) "
                     f"{clean_text(c.text, c.repo)}" for c in chunks)


def format_rows(columns: list[str], rows: list[list], n_rows: int | None = None) -> str:
    """The result rows of the answer prompt (first MAX_PROMPT_ROWS), each through the content filter.
    n_rows: the full row count when `rows` holds only the first ones."""
    n_rows = len(rows) if n_rows is None else n_rows
    shown = rows[:MAX_PROMPT_ROWS]
    out = "\n".join("- " + ", ".join(f"{clean_names(c)}={v}" for c, v in zip(columns, clean_row(columns, r)))
                    for r in shown) or "(no rows)"
    if n_rows > len(shown):
        out += f"\n... {n_rows - len(shown)} more rows"
    return out


def format_history(turns: list[Turn]) -> str:
    if not turns:
        return "(this is the first question)"
    lines = []   # earlier answers can hold raw result rows (workflow.fallback_answer): filtered like everything else
    for t in turns:
        lines.append(f"User: {clean_names(t.question)}")
        lines.append(f"Assistant ({t.behavior}): {clean_names(t.answer[:300])}")
        if t.definition:
            lines.append(f"  definition: {clean_names(t.definition)}")
    return "\n".join(lines)


def history_block(turns: list[Turn] | None) -> str:
    """The answer prompt's view of the conversation: empty for a first question, so a single-turn prompt is
    exactly what it was before follow-ups were supported (and the single-turn tuning data is unchanged)."""
    if not turns:
        return ""
    return ("\nConversation so far (the question below is the user's next message in it: read it in this context, "
            "keep the metric, window and projects it refers back to unless the user changes them, and do not "
            "repeat what was already said):\n" + format_history(turns) + "\n")


def plan(question: str, schema: str, start, end, today, chunks: list[Chunk], history: list[Turn]) -> str:
    return PLAN.format(schema=schema, start=start or "unknown", end=end or "unknown", today=today,
                       context=format_context(chunks), history=format_history(history),
                       question=clean_names(question))


def recheck(plan_prompt: str, ids: list[str], previous: str) -> str:
    """Asked once after a refusal although the context holds documents of a project the question names."""
    return plan_prompt + RECHECK.format(ids=clean_names(", ".join(ids)), previous=clean_names(previous))


def retry(plan_prompt: str, sql: str, error: str) -> str:
    # a DuckDB error can quote a database value (e.g. "could not convert string '<repo name>'")
    return plan_prompt + RETRY.format(sql=clean_names(sql), error=clean_names(error))


def answer(question: str, definition: str, sql: str, columns: list[str], rows: list[list],
           truncated: bool, chunks: list[Chunk], limits: str = "", history: list[Turn] | None = None) -> str:
    """history: the session's earlier turns (memory.py); a follow-up is answered in their context."""
    rows_s = format_rows(columns, rows)
    return ANSWER.format(history=history_block(history), question=clean_names(question),
                         definition=clean_names(definition) or "(none stated)", sql=clean_names(sql) or "(none)",
                         n_rows=len(rows), truncated=", truncated" if truncated else "",
                         columns=", ".join(clean_names(c) for c in columns) or "(none)", rows=rows_s,
                         context=format_context(chunks),
                         limits=f"This is a partial answer. Say clearly what the data cannot tell: {limits}\n"
                         if limits else "")
