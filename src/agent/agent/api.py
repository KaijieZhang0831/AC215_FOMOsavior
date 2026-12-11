"""HTTP API for the frontend.

  POST   /ask                  AskRequest -> AgentResponse (see contracts.py, examples/)
  DELETE /sessions/{id}        forget a conversation
  GET    /health               provider / retriever / database status
  GET    /docs                 interactive docs with the JSON schemas

Agent-level problems (no LLM credentials, SQL that keeps failing, missing database)
come back as 200 with behavior "error", so the frontend handles one response shape.
The database is opened read-only per request and closed again, so the corpus can
swap in a new export between requests. Every /ask writes one log entry with the
behaviour, time per step and any error (request_fields; JSON on Cloud Run, see logs.py).
"""
from __future__ import annotations

import logging
import os
from contextlib import closing
from pathlib import Path

import duckdb
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from . import llm as llm_mod, sqlguard, workflow
from .contracts import AgentResponse, AskRequest
from .memory import SessionMemory
from .retrieval import Retriever, get_retriever

log = logging.getLogger("agent.api")


def data_version(con: duckdb.DuckDBPyConnection) -> str | None:
    """The corpus data version the metrics database was exported from (None for databases without it)."""
    try:   # the exporter (corpus metrics_db) names the column corpus_data_version
        row = con.execute("SELECT corpus_data_version FROM export_meta ORDER BY exported_at DESC LIMIT 1").fetchone()
    except duckdb.Error:
        return None
    return row[0] if row else None


def request_level(resp: AgentResponse) -> int:
    """ERROR when the agent failed, WARNING when it answered in a degraded way, INFO otherwise."""
    if resp.behavior == "error":
        return logging.ERROR
    if resp.trace.answer_error or resp.trace.retrieval_error:
        return logging.WARNING
    return logging.INFO


def request_fields(req: AskRequest, resp: AgentResponse, version: str | None) -> dict:
    """One structured log entry per /ask (jsonPayload on Cloud Logging). The question text is not
    logged, only its length, so nothing a user types ends up in the logs."""
    t = resp.trace
    return {"event": "ask", "session_id": resp.session_id, "behavior": resp.behavior,
            "latency_ms": t.latency_ms, "steps_ms": t.steps_ms, "llm_calls": t.llm_calls,
            "sql_attempts": t.sql_attempts, "retrieved": len(t.retrieved_ids), "model": t.model,
            "data_version": version, "question_chars": len(req.question),
            "error": resp.error, "answer_error": t.answer_error, "retrieval_error": t.retrieval_error}


def create_app(db_path: Path | str | None = None, llm: workflow.LLM | None = None,
               retriever: Retriever | None = None, memory: SessionMemory | None = None) -> FastAPI:
    """Arguments left as None come from the environment (FOMO_DB_PATH, FOMO_LLM, FOMO_RETRIEVER)."""
    db_path = Path(db_path or sqlguard.DB_PATH)
    model = llm_mod.models_label() if llm is None else "custom"
    answer_llm = llm_mod.get_answer_llm() if llm is None else None   # LLM_ANSWER_MODEL, e.g. a tuned model
    llm = llm or llm_mod.get_llm()
    retriever = retriever if retriever is not None else get_retriever()
    memory = memory or SessionMemory()

    app = FastAPI(title="FOMOsavior agent")
    app.add_middleware(CORSMiddleware, allow_origins=os.environ.get("FOMO_CORS_ORIGINS", "*").split(","),
                       allow_methods=["*"], allow_headers=["*"])

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok", "llm": llm_mod.provider_name(), "model": model,
                "retriever": retriever.name if retriever else "none",
                "db": str(db_path), "db_exists": db_path.exists()}

    @app.post("/ask", response_model=AgentResponse)
    def ask(req: AskRequest) -> AgentResponse:
        try:
            con = sqlguard.connect_readonly(db_path)
        except duckdb.Error as e:
            log.error("ask database unavailable: %s", e,
                      extra={"fields": {"event": "ask", "behavior": "error", "error": f"database: {e}"}})
            return AgentResponse(session_id=req.session_id or "", question=req.question, behavior="error",
                                 answer="The database is not available right now.", error=f"database: {e}")
        with closing(con):
            resp = workflow.run(req.question, con, llm=llm, retriever=retriever, memory=memory,
                                session_id=req.session_id, today=workflow.today_from_env(), model=model,
                                answer_llm=answer_llm)
            version = data_version(con)
        problems = "".join(f" {k}={v!r}" for k, v in (("error", resp.error),
                                                         ("answer_error", resp.trace.answer_error)) if v)
        log.log(request_level(resp), "ask session=%s behavior=%s total_ms=%d steps_ms=%s%s", resp.session_id,
                resp.behavior, resp.trace.latency_ms, resp.trace.steps_ms, problems,
                extra={"fields": request_fields(req, resp, version)})
        return resp

    @app.delete("/sessions/{session_id}")
    def forget(session_id: str) -> dict:
        return {"cleared": memory.clear(session_id)}

    return app
