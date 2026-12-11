"""Agent CLI.

  python -m agent ask "Which Rust database projects gained the most stars in the past 30 days?"
  python -m agent ask --json "..."           print the AgentResponse JSON the API returns
  python -m agent ask --baseline "..."       one-call baseline (no retrieval, checks or answer step)
  python -m agent chat                       multi-turn session in the terminal (short-term memory)
  python -m agent serve [--port 8000]        HTTP API for the frontend (see api.py)
  python -m agent evaluate [--fill-expected [--overwrite]] [--agent baseline|workflow|gold]
                           [--limit N] [--max-llm-calls N] [--min-interval SECONDS]
                                             exits 3 when the model could not be used (evaluate.py)
  python -m agent compare [--plain gemini,claude,openai]   agent vs plain LLMs, latency per step
  python -m agent fake-db [--out data/fake.duckdb]   synthetic snapshot for offline work

Config comes from the environment: FOMO_DB_PATH, FOMO_LLM, FOMO_RETRIEVER (see README).
`serve` also reads FOMO_DATA_BUCKET (download the latest data first, agent/fetch_data.py),
FOMO_LOG_FORMAT (json | text, agent/logs.py) and PORT (Cloud Run).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

from . import evaluate, sqlguard, workflow
from .contracts import AgentResponse
from .llm import get_llm, model_name
from .memory import SessionMemory
from .retrieval import get_retriever


_today = workflow.today_from_env


def print_response(r: AgentResponse) -> None:
    print(f"behavior: {r.behavior}")
    print(f"answer:   {r.answer}")
    if r.definition:
        print(f"definition: {r.definition}")
    if r.sql:
        print(f"sql:\n  {r.sql}")
    if r.table:
        print(" | ".join(r.table.columns))
        for row in r.table.rows[:20]:
            print(" | ".join(str(v) for v in row))
    if r.sources:
        print("sources: " + ", ".join(c.id for c in r.sources))
    if r.error:
        print(f"error:    {r.error}")
    if r.trace.answer_error:
        print(f"answer step failed, result written out instead: {r.trace.answer_error}")
    steps = " ".join(f"{k}={v}" for k, v in r.trace.steps_ms.items())
    print(f"[data {r.data_window.start}..{r.data_window.end} | model {r.trace.model} | "
          f"{r.trace.llm_calls} LLM calls | {r.trace.latency_ms} ms: {steps}]")


def cmd_ask(args) -> int:
    with closing(sqlguard.connect_readonly()) as con:
        if args.baseline:
            from .baseline import answer
            a = answer(args.question, con, today=_today())
            print(f"behavior: {a.behavior}\nmessage:  {a.message}\nsql:\n  {a.sql}\nerror:    {a.error}")
            for r in a.rows[:20]:
                print(" | ".join(str(v) for v in r))
            return 0
        r = workflow.run(args.question, con, llm=get_llm(), retriever=get_retriever(),
                         today=_today(), model=model_name())
    if args.json:
        print(r.model_dump_json(indent=2))
    else:
        print_response(r)
    return 0


def cmd_chat(_args) -> int:
    llm, retriever, memory, session = get_llm(), get_retriever(), SessionMemory(), None
    print("FOMOsavior chat. Empty line or Ctrl-D to quit.")
    while True:
        try:
            q = input("\n> ").strip()
        except EOFError:
            return 0
        if not q:
            return 0
        with closing(sqlguard.connect_readonly()) as con:
            r = workflow.run(q, con, llm=llm, retriever=retriever, memory=memory, session_id=session,
                             today=_today(), model=model_name())
        session = r.session_id
        print_response(r)


def cmd_serve(args) -> int:
    import uvicorn

    from . import logs
    from .api import create_app
    use_json = logs.setup()
    bucket = os.environ.get("FOMO_DATA_BUCKET")
    if bucket:   # Cloud Run: no mounted data/, so copy the newest published version first
        from .fetch_data import fetch
        fetch(bucket, sqlguard.DB_PATH, os.environ.get("FOMO_CORPUS_DIR") or "data")
    # with JSON logs, uvicorn's own loggers (startup, access) go through the same JSON handler
    extra = {"log_config": None} if use_json else {}
    uvicorn.run(create_app(), host=args.host, port=args.port, **extra)   # create_app loads the fetched files
    return 0


def cmd_retrieval_eval(args) -> int:
    from . import retrieval_eval

    questions = retrieval_eval.load_questions(args.bench)
    reports = []
    shared = None     # the hybrid's two sides, built once and cached, so every weight setting reuses their results
    for spec in (x.strip() for x in args.retrievers.split(",") if x.strip()):
        if spec.startswith("hybrid"):          # "hybrid" or "hybrid=1:3" (keyword:vector weights)
            from .retrieval import HybridRetriever, hybrid_weights
            if shared is None:
                base = get_retriever("hybrid")
                shared = (retrieval_eval.Cached(base.keyword), retrieval_eval.Cached(base.vector))
            retriever = HybridRetriever(*shared, weights=hybrid_weights(spec.partition("=")[2] or None))
            retriever.name = spec
        else:
            retriever = get_retriever(spec)
        reports.append(retrieval_eval.evaluate(retriever, questions, k=args.k))
    print(f"{len(questions)} questions with evidence documents, k = {args.k}\n")
    print(retrieval_eval.compare(reports))
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps(reports, indent=1) + "\n", encoding="utf-8")
        print(f"\nfull report: {args.out}")
    return 0


def cmd_fake_db(args) -> int:
    from .fakes import SCHEMA, build_fake_db
    out = Path(args.out)
    if out.resolve() == sqlguard.DB_PATH.resolve() or out.name == "fomo.duckdb":
        print(f"refusing to write fake data to {out}: that is where the real snapshot lives")
        return 1
    if out.exists() and args.force:
        out.unlink()
    path = build_fake_db(out, args.schema or SCHEMA, end=date.fromisoformat(args.end))
    print(f"wrote {path}. Use it with FOMO_DB_PATH={path}")
    return 0


def seconds(value: str) -> float:
    s = float(value)
    if s < 0:
        raise argparse.ArgumentTypeError(f"{value} is negative")
    return s


def positive_int(value: str) -> int:
    n = int(value)
    if n < 1:
        raise argparse.ArgumentTypeError(f"{value} is not a positive number")
    return n


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="agent")
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("ask")
    a.add_argument("question")
    a.add_argument("--json", action="store_true", help="print the AgentResponse JSON")
    a.add_argument("--baseline", action="store_true", help="use the one-call baseline agent")
    a.set_defaults(fn=cmd_ask)
    sub.add_parser("chat").set_defaults(fn=cmd_chat)
    s = sub.add_parser("serve")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=int(os.environ.get("PORT", 8000)))   # Cloud Run sets PORT
    s.set_defaults(fn=cmd_serve)
    e = sub.add_parser("evaluate")
    e.add_argument("--fill-expected", action="store_true")
    e.add_argument("--overwrite", action="store_true")
    e.add_argument("--agent", choices=["baseline", "workflow", "gold"], default="baseline")
    e.add_argument("--bench", help="benchmark file (default benchmark/questions/questions_ms2.json)")
    e.add_argument("--judge", action="store_true", help="rubric benchmarks: grade answers with the LLM")
    e.add_argument("--split", choices=["train", "validation", "test"],
                   help="only this split of benchmark/splits/split_v1.json (report scores on test)")
    e.add_argument("--split-file", help="split file (default benchmark/splits/split_v1.json)")
    e.add_argument("--wandb", action="store_true", help="log the scores to Weights & Biases (needs --group tracking)")
    e.add_argument("--report-out", help="also write the report to this path (Vertex AI pipeline output)")
    e.add_argument("--limit", type=positive_int, help="smoke run: only the first N questions (after --split)")
    e.add_argument("--max-llm-calls", type=positive_int,
                   help="stop the run when N model calls (agent + judge) have been sent; it then exits nonzero "
                        "(default with a real model: 300, see agent/budget.py)")
    e.add_argument("--min-interval", type=seconds, metavar="SECONDS",
                   help="wait at least this long between two model calls (default with a real model: 5)")
    e.set_defaults(fn=evaluate.main)
    c = sub.add_parser("compare", help="agent vs plain LLMs + latency per step (needs the compare group)")
    c.add_argument("--plain", help="comma-separated: gemini,claude,openai (default: all three)")
    c.add_argument("--questions", help="JSON list of questions (default: the built-in set)")
    c.set_defaults(fn=lambda a: __import__("agent.compare", fromlist=["main"]).main(a))
    r = sub.add_parser("retrieval-eval", help="Hit@k / MRR of retrievers on the questions that name evidence documents (no LLM)")
    r.add_argument("--bench", default="benchmark/questions/questions_ms3.json")
    r.add_argument("--retrievers", default="corpus,http,hybrid", help="comma-separated FOMO_RETRIEVER kinds, baseline first; hybrid=1:3 sets keyword:vector weights")
    r.add_argument("--k", type=int, default=5)
    r.add_argument("--out", help="write the full report (per question) as JSON")
    r.set_defaults(fn=cmd_retrieval_eval)
    f = sub.add_parser("fake-db")
    f.add_argument("--out", default="data/fake.duckdb")
    f.add_argument("--schema", help="metrics schema.sql (default: src/corpus/corpus/metrics_schema.sql from this checkout)")
    f.add_argument("--end", default=(date.today() - timedelta(days=1)).isoformat(),
                   help="last day of fake data (default: yesterday)")
    f.add_argument("--force", action="store_true", help="replace --out if it exists")
    f.set_defaults(fn=cmd_fake_db)
    args = p.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
