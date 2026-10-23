"""HTTP API for the frontend.

  POST   /ask                  AskRequest -> AgentResponse (see contracts.py, examples/)
  DELETE /sessions/{id}        forget a conversation
  GET    /health               provider / retriever / database status
  GET    /docs                 interactive docs with the JSON schemas

Agent-level problems (no LLM credentials, SQL that keeps failing, missing database)
come back as 200 with behavior "error", so the frontend handles one response shape.
The database is opened read-only per request and closed again, so the corpus can
swap in a new export between requests.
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


def create_app(db_path: Path | str | None = None, llm: workflow.LLM | None = None,
               retriever: Retriever | None = None, memory: SessionMemory | None = None) -> FastAPI:
    """Arguments left as None come from the environment (FOMO_DB_PATH, FOMO_LLM, FOMO_RETRIEVER)."""
    db_path = Path(db_path or sqlguard.DB_PATH)
    model = llm_mod.model_name() if llm is None else "custom"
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
            return AgentResponse(session_id=req.session_id or "", question=req.question, behavior="error",
                                 answer="The database is not available right now.", error=f"database: {e}")
        with closing(con):
            resp = workflow.run(req.question, con, llm=llm, retriever=retriever, memory=memory,
                                session_id=req.session_id, today=workflow.today_from_env(), model=model)
        problems = "".join(f" {k}={v!r}" for k, v in (("error", resp.error),
                                                         ("answer_error", resp.trace.answer_error)) if v)
        log.info("ask session=%s behavior=%s total_ms=%d steps_ms=%s%s", resp.session_id, resp.behavior,
                 resp.trace.latency_ms, resp.trace.steps_ms, problems)
        return resp

    @app.delete("/sessions/{session_id}")
    def forget(session_id: str) -> dict:
        return {"cleared": memory.clear(session_id)}

    return app
