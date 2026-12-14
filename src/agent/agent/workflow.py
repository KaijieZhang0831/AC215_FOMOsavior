"""Agent workflow: question -> retrieve -> plan (LLM) -> guarded SQL -> answer (LLM).

  1. retrieve   top-k chunks from the RAG retriever (optional)
  2. plan       LLM decides answer / partial / clarify / refuse and writes SQL + metric
                definition (or answers from the retrieved context, e.g. a README); a refusal
                although the context holds documents of a project the question names is
                asked about once more (prompts.RECHECK)
  3. execute    sqlguard checks and runs the SQL read-only; on failure the LLM gets the
                error and one more try
  4. answer     LLM turns the rows (and cited context) into a short answer
  5. remember   the turn goes into short-term memory for follow-up questions

Unlike baseline.py (one call, no checks) this never raises: problems come back as
behavior "error" with the reason, so the API and the benchmark can show them.
"""
from __future__ import annotations

import json
import os
import re
import time
import uuid
from contextlib import contextmanager
from datetime import date
from typing import Callable

import duckdb

from . import prompts, sqlguard
from .content_filter import clean_chunk, clean_table
from .contracts import AgentResponse, Chunk, DataWindow, Table, Trace, jsonable
from .memory import SessionMemory, Turn
from .retrieval import Retriever, named_repos
from .schema_context import data_window, describe, star_coverage_note

LLM = Callable[[str], str]
BEHAVIORS = ("answer", "partial", "clarify", "refuse")
ANSWERING = ("answer", "partial")  # behaviors that run SQL / use context and get an answer step
_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$")


def today_from_env() -> date | None:
    """FOMO_TODAY pins "today" (e.g. for demos on a frozen snapshot); None means date.today()."""
    value = os.environ.get("FOMO_TODAY")
    return date.fromisoformat(value) if value else None


def parse_json(raw: str | None) -> dict | None:
    """Parse an LLM JSON reply, tolerating ```json fences and text around the object."""
    s = _FENCE.sub("", (raw or "").strip())
    for candidate in (s, s[s.find("{"): s.rfind("}") + 1]):
        try:
            out = json.loads(candidate)
            return out if isinstance(out, dict) else None
        except ValueError:
            continue
    return None


def _fmt(v) -> str:
    if v is None:
        return "-"
    if isinstance(v, bool):
        return str(v)
    if isinstance(v, int):
        return f"{v:,}"
    if isinstance(v, float):
        return f"{v:,.2f}"
    return str(v)


def fallback_answer(table: Table | None, definition: str, has_sources: bool, top: int = 5) -> str:
    """The answer when the answer call fails: say so, then the result itself (first `top` rows)."""
    head = "The written answer could not be generated this time"
    if table is None:
        return head + (", but the sources it would use are listed." if has_sources else ".")
    defn = f" ({definition})" if definition else ""
    if not table.rows:
        return f"{head}. The query returned no rows{defn}."
    rows = "; ".join(f"{i}. " + ", ".join(f"{c} {_fmt(v)}" for c, v in zip(table.columns, r))
                     for i, r in enumerate(table.rows[:top], 1))
    more = f" ({len(table.rows)} rows in total)" if len(table.rows) > top else ""
    return f"{head}, so here is the query result{defn}: {rows}{more}."


def run(question: str, con: duckdb.DuckDBPyConnection, *, llm: LLM,
        retriever: Retriever | None = None, memory: SessionMemory | None = None,
        session_id: str | None = None, today: date | None = None, k: int = 5,
        model: str = "", answer_llm: LLM | None = None) -> AgentResponse:
    """answer_llm, if given, writes the step-4 answer (e.g. a fine-tuned model); llm does everything else."""
    t0 = time.monotonic()
    session_id = session_id or uuid.uuid4().hex[:12]
    trace = Trace(model=model)
    resp = AgentResponse(session_id=session_id, question=question, behavior="error", answer="", trace=trace)

    def call(prompt: str, fn: LLM = llm) -> dict | None:
        trace.llm_calls += 1
        try:
            return parse_json(fn(prompt))
        except Exception as e:  # network, quota, missing credentials...
            resp.error = f"LLM call failed: {type(e).__name__}: {e}"
            return None

    @contextmanager
    def timed(step: str):
        """Add the wall time of the block to trace.steps_ms[step] (summed if a step repeats)."""
        t = time.monotonic()
        try:
            yield
        finally:
            trace.steps_ms[step] = trace.steps_ms.get(step, 0) + int((time.monotonic() - t) * 1000)

    def fail(msg: str) -> AgentResponse:
        resp.behavior, resp.error = "error", resp.error or msg
        resp.answer = f"Sorry, I couldn't answer that: {resp.error}"
        return resp

    # 1. retrieve
    chunks: list[Chunk] = []
    if retriever is not None:
        try:
            with timed("retrieve"):
                chunks = retriever.retrieve(question, k)
            # a retriever that answered in a degraded way says so (HybridRetriever with one side down)
            trace.retrieval_error = getattr(retriever, "last_error", None)
        except Exception as e:  # answer without context rather than fail
            trace.retrieval_error = f"{type(e).__name__}: {e}"
    trace.retrieved_ids = [c.id for c in chunks]
    history = memory.get(session_id) if memory else []

    try:
        with timed("schema"):
            start, end = data_window(con)
            schema = describe(con)
        resp.data_window = DataWindow(start=jsonable(start), end=jsonable(end))

        # 2. plan
        plan_prompt = prompts.plan(question, schema, start, end, today or date.today(), chunks, history)
        with timed("plan"):
            plan = call(plan_prompt)
        if plan is None:
            return fail("the LLM did not return valid JSON")
        behavior = plan.get("behavior")
        if behavior not in BEHAVIORS:
            return fail(f"unknown behavior {behavior!r}")
        if behavior == "refuse":
            own = [c.id for c in chunks if c.repo and named_repos(question, [c.repo])]
            if own:   # the planner's largest error was refusing with the answer in the context
                with timed("recheck"):
                    again = call(prompts.recheck(plan_prompt, own, plan.get("message") or ""))
                if again is not None and again.get("behavior") in BEHAVIORS:
                    plan, behavior = again, again["behavior"]
                else:
                    resp.error = None   # the first refusal stands
        cited = set(plan.get("context_ids") or [])
        resp.behavior = behavior
        resp.sources = [c for c in chunks if c.id in cited]
        resp.definition = plan.get("definition") or ""
        if behavior not in ANSWERING:
            resp.answer = plan.get("message") or ""
            return resp

        # 3. execute (one retry with the error message)
        sql = (plan.get("sql") or "").strip()
        rows: list[list] = []
        if sql:
            for attempt in (1, 2):
                trace.sql_attempts = attempt
                try:
                    with timed("query"):
                        res = sqlguard.run(con, sql)
                    break
                except Exception as e:
                    err = f"{type(e).__name__}: {e}"
                    if attempt == 2:
                        resp.sql = sql
                        return fail(f"SQL failed twice: {err}")
                    with timed("retry"):
                        fixed = call(prompts.retry(plan_prompt, sql, err))
                    sql = ((fixed or {}).get("sql") or "").strip()
                    if not sql:
                        return fail(f"SQL failed and no corrected query came back: {err}")
                    resp.definition = (fixed or {}).get("definition") or resp.definition
            rows = [[jsonable(v) for v in r] for r in res.rows]
            resp.sql = sql
            resp.table = Table(columns=res.columns, rows=rows, truncated=res.truncated)
            # a total of daily star changes says which days were measured, whatever the planner wrote
            # (schema_context.star_coverage_note): the answer step reads the definition and the page shows it
            note = star_coverage_note(con, sql)
            if note:
                resp.definition = f"{resp.definition} {note}".strip()
        elif not resp.sources:
            return fail(f"the LLM chose {behavior!r} but gave neither SQL nor context")

        # 4. answer; if this call fails, the result itself is written out instead
        with timed("answer"):
            out = call(prompts.answer(question, resp.definition, resp.sql,
                                      resp.table.columns if resp.table else [], rows,
                                      resp.table.truncated if resp.table else False, resp.sources,
                                      limits=plan.get("message") if behavior == "partial" else "",
                                      history=history),
                       answer_llm or llm)
        resp.answer = (out or {}).get("answer") or ""
        if not resp.answer:
            trace.answer_error = resp.error or ("no valid JSON from the LLM" if out is None else "no answer in the LLM reply")
            resp.answer = " ".join(filter(None, [fallback_answer(clean_table(resp.table), resp.definition, bool(resp.sources)),
                                                 plan.get("message")]))
        resp.error = None  # the result stands; trace.answer_error says why the text is a fallback
        return resp
    except duckdb.Error as e:  # e.g. describe() on a database without the expected views
        return fail(f"database error: {e}")
    finally:
        trace.latency_ms = int((time.monotonic() - t0) * 1000)
        # 5. remember (errors are left out so they don't confuse the next turn)
        if memory is not None and resp.behavior != "error":
            memory.add(session_id, Turn(question, resp.behavior, resp.answer, resp.sql, resp.definition))
        # 6. the sources leave as the prompts had them: flagged passages withheld (content_filter.py)
        resp.sources = [clean_chunk(c) for c in resp.sources]
