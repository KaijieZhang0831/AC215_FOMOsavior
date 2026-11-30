"""Score one answer model on the test split, on the data the benchmark was written on.

    python -m training evaluate                                   the agent as deployed (one model for every step)
    python -m training evaluate --answer-model gemini-3.5-flash --answer-location us   the untuned base model
    python -m training evaluate --answer-model projects/.../endpoints/123 --answer-location us
                                                                  the tuned model writes the answers
    python -m training evaluate --retriever hybrid --retriever-url https://fomo-rag-api-...run.app
                                                                  same models, hybrid retrieval instead of keyword

Fine-tuning changes only the answer step (README, "Fine-tuning"), so planning and SQL stay on the agent's
model (LLM_MODEL) and the answer step gets --answer-model (LLM_ANSWER_MODEL in src/agent/agent/llm.py).
Behaviour and SQL are the same for every answer model; what differs is the answer text, which only the
rubric judge grades, so the run always uses --judge on the agent-written benchmark's test split.

    python -m training evaluate --limit 5 --no-wandb              smoke run: the first 5 test questions only

Steps: copy the frozen snapshot (fomo.duckdb + documents) the benchmark was written on from the bucket,
then run `agent evaluate --agent workflow --split test --judge --wandb` on it.

The exit code is `agent evaluate`'s: 0, or agent.evaluate.EXIT_MODEL_FAILURE (3) when the run stopped because
the provider denied access (or --max-llm-calls ran out), or when no model call succeeded. A pipeline step
(pipeline.py) runs this command as its container, so such a run fails the step instead of passing as an
evaluation. The report, with the questions scored before the stop, is still written to --report-out.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def evaluation_env(args, data_dir: Path) -> dict[str, str]:
    """The agent settings of one evaluation run. Retrieval is keyword search over the snapshot's documents
    unless --retriever says otherwise; http and hybrid also need --retriever-url (the retrieval service, whose
    index must be built from the same data version as the snapshot)."""
    retriever = getattr(args, "retriever", "") or "corpus"
    url = getattr(args, "retriever_url", "") or ""
    if retriever in ("http", "hybrid") and not url:
        raise ValueError(f"--retriever {retriever} needs --retriever-url")
    # "today" needs no pinning: agent evaluate takes it from the benchmark's snapshot_date
    env = {"FOMO_DB_PATH": str(data_dir / "fomo.duckdb"), "FOMO_CORPUS_DIR": str(data_dir),
           "FOMO_RETRIEVER": retriever}
    if url:
        env["FOMO_RETRIEVER_URL"] = url
    if args.answer_model:
        env["LLM_ANSWER_MODEL"] = args.answer_model
    if args.answer_location:
        env["GCP_ANSWER_LOCATION"] = args.answer_location
    return env


def main(args) -> int:
    from .credentials import load_wandb_key
    bench_path = Path(args.bench).resolve()   # paths are resolved before the chdir below
    bench = json.loads(bench_path.read_text(encoding="utf-8"))
    data_dir = Path(args.data_dir).resolve()
    env = evaluation_env(args, data_dir)
    os.environ.update(env)   # before importing the agent: sqlguard reads FOMO_DB_PATH at import
    os.chdir(ROOT)           # agent evaluate reads benchmark/splits and writes benchmark/results from the repo root

    from agent import __main__ as agent_cli
    from agent.fetch_data import fetch
    if not args.no_fetch:
        version = fetch(args.serving, env["FOMO_DB_PATH"], data_dir, version=bench["data_version"])
        print(f"snapshot {version} -> {data_dir}")
    argv = ["evaluate", "--agent", "workflow", "--bench", str(bench_path), "--split", args.split, "--judge"]
    if args.report_out:
        argv += ["--report-out", str(Path(args.report_out).resolve())]
    for flag in ("limit", "max_llm_calls"):   # run controls of `agent evaluate`; it rejects values below 1
        if getattr(args, flag, None) is not None:
            argv += [f"--{flag.replace('_', '-')}", str(getattr(args, flag))]
    if not args.no_wandb:
        load_wandb_key()
        argv.append("--wandb")
    return agent_cli.main(argv)
