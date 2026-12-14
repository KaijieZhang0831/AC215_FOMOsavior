"""HTTP API for the frontend.

  POST   /ask                  AskRequest -> AgentResponse (see contracts.py, examples/)
                               429 when a request limit is reached (see ratelimit.py)
  DELETE /sessions/{id}        forget a conversation
  GET    /health               provider / retriever / database status
  GET    /docs                 interactive docs with the JSON schemas

Agent-level problems (no LLM credentials, SQL that keeps failing, missing database)
come back as 200 with behavior "error", so the frontend handles one response shape.
The database is opened read-only per request and closed again, so the corpus can
swap in a new export between requests. Every /ask writes one log entry with the
behaviour, time per step and any error (request_fields; JSON on Cloud Run, see logs.py).
A request over a limit is refused before the agent runs: 429, no LLM call, one "rate_limited" log entry.

Model access stop: every model call goes through one CircuitBreaker (circuit.py) per process. The first call
the provider refuses with a 403 (a policy restriction or a missing permission) opens it, and from then on /ask
answers with behavior "error" and calls no model, retriever or database ("model_stopped" log entry). /health
reports the stop but still answers 200, so a liveness probe does not restart the pod and close the breaker
again. Only a new process closes it: a restart or a new rollout of the pod (e.g. scripts/deploy_gke.sh llm).
Calls already in flight when the 403 arrives finish; a 429 or 5xx does not open it (llm.py retries those).
"""
from __future__ import annotations

import logging
import os
from contextlib import closing
from pathlib import Path

import duckdb
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware

from . import demand_fields, llm as llm_mod, sqlguard, workflow
from .circuit import CircuitBreaker
from .content_filter import clean_table
from .contracts import AgentResponse, AskRequest, FeedbackRequest
from .memory import SessionMemory
from .ratelimit import RateLimiter, client_key, forwarded_hops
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


def request_fields(req: AskRequest, resp: AgentResponse, version: str | None, demand: bool = False) -> dict:
    """One structured log entry per /ask (jsonPayload on Cloud Logging). The question text is never logged, only
    its length; with demand logging on (FOMO_DEMAND_LOG=1, off by default) also a few keywords, repos, SQL areas
    and cited posts (demand_fields.py), for the offline demand report (python -m training.demand)."""
    t = resp.trace
    fields = {"event": "ask", "session_id": resp.session_id, "behavior": resp.behavior, "route": t.route,
            "latency_ms": t.latency_ms, "steps_ms": t.steps_ms, "llm_calls": t.llm_calls,
            "sql_attempts": t.sql_attempts, "retrieved": len(t.retrieved_ids), "model": t.model,
            "data_version": version, "question_chars": len(req.question),
            "error": resp.error, "answer_error": t.answer_error, "retrieval_error": t.retrieval_error}
    if demand:
        fields.update(demand_fields.fields(req.question, resp.sql, resp.sources))
    return fields


STOPPED_ANSWER = ("The model is switched off: the provider refused a request, so this service stopped calling "
                  "it. Please try again later.")


def stopped_response(req: AskRequest, stopped: dict) -> AgentResponse:
    """The answer to every question once the breaker is open: no model, retriever or database is touched."""
    return AgentResponse(session_id=req.session_id or "", question=req.question, behavior="error",
                         answer=STOPPED_ANSWER,
                         error=f"model stopped after {stopped['reason']} at the {stopped['step']} step: "
                               f"{stopped['error']}")


def create_app(db_path: Path | str | None = None, llm: workflow.LLM | None = None,
               retriever: Retriever | None = None, memory: SessionMemory | None = None,
               limiter: RateLimiter | None = None) -> FastAPI:
    """Arguments left as None come from the environment (FOMO_DB_PATH, FOMO_LLM, FOMO_RETRIEVER,
    and for the request limits FOMO_RATE_PER_CLIENT, FOMO_RATE_GLOBAL, FOMO_DAILY_CAP)."""
    db_path = Path(db_path or sqlguard.DB_PATH)
    if limiter is None:   # the default limits protect a real model; a fake or injected LLM calls nothing
        limiter = RateLimiter.from_env(real_llm=llm is None and llm_mod.provider_name() != "fake")
    hops = forwarded_hops()
    model = llm_mod.models_label() if llm is None else "custom"
    answer_llm = llm_mod.get_answer_llm() if llm is None else None   # LLM_ANSWER_MODEL, e.g. a tuned model
    llm = llm or llm_mod.get_llm()
    # one breaker for both models: a 403 from either stops every model call of this process (module docstring)
    breaker = CircuitBreaker()
    llm = breaker.guard(llm, "plan")
    answer_llm = breaker.guard(answer_llm, "answer") if answer_llm is not None else None
    retriever = retriever if retriever is not None else get_retriever()
    memory = memory or SessionMemory()

    log.info("request limits for /ask: %s", limiter.describe())
    demand_log = demand_fields.enabled()
    log.info("demand logging (keywords and feedback, FOMO_DEMAND_LOG): %s", "on" if demand_log else "off")

    app = FastAPI(title="FOMOsavior agent")
    app.add_middleware(CORSMiddleware, allow_origins=os.environ.get("FOMO_CORS_ORIGINS", "*").split(","),
                       allow_methods=["*"], allow_headers=["*"])

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok", "llm": llm_mod.provider_name(), "model": model,
                "retriever": retriever.name if retriever else "none",
                "db": str(db_path), "db_exists": db_path.exists(),
                "model_stopped": breaker.stopped,   # None while model calls are allowed; still a 200 when set
                "demand_log": demand_log}

    @app.post("/ask", response_model=AgentResponse,
              responses={429: {"description": "A request limit is reached. detail: {error, limit, retry_after_s, "
                                              "message}; the Retry-After header has the seconds to wait."}})
    def ask(req: AskRequest, request: Request) -> AgentResponse:
        if breaker.stopped is not None:   # checked before the limits, so a stopped service uses no quota
            log.error("ask refused: model stopped after %s", breaker.stopped["reason"],
                      extra={"fields": {"event": "model_stopped", "behavior": "error", **breaker.stopped}})
            return stopped_response(req, breaker.stopped)
        refused = limiter.check(client_key(request, hops))
        if refused:
            log.warning("ask refused: %s limit, retry after %d s", refused.limit, refused.retry_after_s,
                        extra={"fields": {"event": "rate_limited", "limit": refused.limit,
                                          "retry_after_s": refused.retry_after_s}})
            raise HTTPException(status_code=429, detail=refused.detail(),
                                headers={"Retry-After": str(refused.retry_after_s)})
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
        # the table leaves with the rows the answer prompt had: flagged names and descriptions withheld
        # (content_filter.py). workflow.run keeps the query's own rows, which the benchmark compares.
        resp.table = clean_table(resp.table)
        if breaker.stopped is not None:   # closed when this question started, so this question opened it
            # (a refused answer step still ends in a fallback answer from the rows, so behavior can be "answer")
            log.error("model stopped after %s at the %s step; no further model calls until a restart",
                      breaker.stopped["reason"], breaker.stopped["step"],
                      extra={"fields": {"event": "model_stopped", "behavior": "error", **breaker.stopped}})
        problems = "".join(f" {k}={v!r}" for k, v in (("error", resp.error),
                                                         ("answer_error", resp.trace.answer_error)) if v)
        log.log(request_level(resp), "ask session=%s behavior=%s total_ms=%d steps_ms=%s%s", resp.session_id,
                resp.behavior, resp.trace.latency_ms, resp.trace.steps_ms, problems,
                extra={"fields": request_fields(req, resp, version, demand_log)})
        return resp

    # no model is called, so this limit only keeps a script from filling the log; it is not FOMO_RATE_*
    feedback_limit = RateLimiter(per_client=20, per_minute=300)

    @app.post("/feedback")
    def feedback(req: FeedbackRequest, request: Request) -> dict:
        refused = feedback_limit.check(client_key(request, hops))
        if refused:
            raise HTTPException(status_code=429, detail=refused.detail(),
                                headers={"Retry-After": str(refused.retry_after_s)})
        if not demand_log:            # off by default: accepted, so the page works, but nothing is kept
            return {"ok": True, "recorded": False}
        fields = demand_fields.feedback_fields(req.session_id, req.helpful, req.comment)
        log.info("feedback session=%s helpful=%s", req.session_id, req.helpful, extra={"fields": fields})
        return {"ok": True, "recorded": True}

    @app.delete("/sessions/{session_id}")
    def forget(session_id: str) -> dict:
        return {"cleared": memory.clear(session_id)}

    return app
