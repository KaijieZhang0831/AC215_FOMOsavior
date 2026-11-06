"""Score one answer model on the test split, on the data the benchmark was written on.

    python -m training evaluate                                   the agent as deployed (one model for every step)
    python -m training evaluate --answer-model gemini-2.5-flash   the untuned base model writes the answers
    python -m training evaluate --answer-model projects/.../endpoints/123 --answer-location us-central1
                                                                  the tuned model writes the answers

Fine-tuning changes only the answer step (README, "Fine-tuning"), so planning and SQL stay on the agent's
model (LLM_MODEL) and the answer step gets --answer-model (LLM_ANSWER_MODEL in src/agent/agent/llm.py).
Behaviour and SQL are the same for every answer model; what differs is the answer text, which only the
rubric judge grades, so the run always uses --judge on the agent-written benchmark's test split.

Steps: copy the frozen snapshot (fomo.duckdb + documents) the benchmark was written on from the bucket,
then run `agent evaluate --agent workflow --split test --judge --wandb` on it.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def main(args) -> int:
    from .credentials import load_wandb_key
    bench_path = Path(args.bench).resolve()   # paths are resolved before the chdir below
    bench = json.loads(bench_path.read_text(encoding="utf-8"))
    data_dir = Path(args.data_dir).resolve()
    # "today" needs no pinning: agent evaluate takes it from the benchmark's snapshot_date
    env = {"FOMO_DB_PATH": str(data_dir / "fomo.duckdb"), "FOMO_CORPUS_DIR": str(data_dir),
           "FOMO_RETRIEVER": "corpus"}
    if args.answer_model:
        env["LLM_ANSWER_MODEL"] = args.answer_model
    if args.answer_location:
        env["GCP_ANSWER_LOCATION"] = args.answer_location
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
    if not args.no_wandb:
        load_wandb_key()
        argv.append("--wandb")
    return agent_cli.main(argv)
