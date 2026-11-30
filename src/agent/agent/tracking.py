"""Weights & Biases logging for benchmark runs: `agent evaluate --wandb`.

One W&B run per evaluation (job_type "eval", project $WANDB_PROJECT, default "fomosavior"), in the same
project as the fine-tuning runs of src/training, so a tuned model's scores sit next to the base model's:

  config   benchmark file and version, agent (workflow / baseline / gold), LLM provider and model,
           split (e.g. test of split_v1), the data version of the database it ran on
  summary  accuracy overall, per expected behaviour (answer / partial / clarify / refuse) and per category;
           for rubric benchmarks graded with --judge, coverage of must_address, pass rate and red flags hit
  table    one row per question: expected vs got, result, error

A run that stopped early (evaluate.py: the provider denied access, or the call budget ran out) is logged with
what it scored, but marked: `stopped` and `n_not_run` in the summary, "-stopped" in the name, state failed.

Needs the optional dependency group: `uv run --group tracking python -m agent evaluate ... --wandb`.
WANDB_API_KEY logs in; WANDB_MODE=offline keeps the run on disk.
"""
from __future__ import annotations

import os
from collections import Counter, defaultdict


def summarize(report: dict) -> dict:
    """Accuracy numbers from an evaluate() report (correct / (correct + wrong); unlabeled items excluded)."""
    def acc(c: Counter):
        scored = c["correct"] + c["wrong"]
        return round(c["correct"] / scored, 4) if scored else None

    total, by_behaviour, by_category = Counter(), defaultdict(Counter), defaultdict(Counter)
    for it in report["items"]:
        total[it["result"]] += 1
        by_behaviour[it["expected"]][it["result"]] += 1
        by_category[it["category"]][it["result"]] += 1
    out = {"accuracy": acc(total), "n_items": len(report["items"]), "n_correct": total["correct"],
           "n_agent_errors": sum(it.get("got") == "error" for it in report["items"]),
           "n_wrong": total["wrong"], "n_unlabeled": total["unlabeled"], "n_skipped": len(report.get("skipped") or [])}
    if report.get("stopped"):   # the run ended early (evaluate.py): the numbers cover only the questions scored
        out["stopped"] = report["stopped"]["reason"]
        out["n_not_run"] = len(report["stopped"].get("not_run") or [])
    out.update({f"accuracy/behaviour/{b}": acc(c) for b, c in by_behaviour.items()})
    out.update({f"accuracy/category/{k}": acc(c) for k, c in by_category.items()})
    if report.get("rubric"):
        judged = sum(v["judged"] for v in report["rubric"].values())
        out["rubric/judge_failed"] = sum(v.get("failed", 0) for v in report["rubric"].values())
        if judged:
            out["rubric/coverage"] = round(sum(v["coverage"] * v["judged"] for v in report["rubric"].values()
                                               if v["judged"]) / judged, 4)
            out["rubric/red_flags"] = sum(v["red_flags"] for v in report["rubric"].values())
            # share of judged items with coverage >= rubric.PASS_COVERAGE and no red flag
            out["rubric/pass_rate"] = round(sum(v.get("passed", 0) for v in report["rubric"].values()) / judged, 4)
    return {k: v for k, v in out.items() if v is not None}


def answer_tag(answer_model: str | None) -> str:
    """Run-name suffix naming the model that wrote the answers, so the deployed / base / tuned evaluations
    (`training evaluate [--answer-model M]`) are told apart in the W&B run list, not only in their config:
    'gemini-2.5-flash' -> '-answer-gemini-2.5-flash', 'projects/p/locations/r/endpoints/123' -> '-answer-endpoint-123'."""
    if not answer_model:
        return ""
    parts = answer_model.rstrip("/").split("/")
    return "-answer-" + (f"endpoint-{parts[-1]}" if len(parts) > 1 else parts[-1])


def run_name(report: dict, config: dict) -> str:
    """The W&B run name. A run on the first N questions (--limit) and a run that stopped early say so in the
    name, so neither reads as a full evaluation in the run list; a full run's name is unchanged."""
    name = (f"eval-{config.get('benchmark_file', 'bench')}-{config.get('agent')}-{config.get('split') or 'all'}"
            + answer_tag(config.get("answer_model")))
    if config.get("limit"):
        name += f"-limit{config['limit']}"
    return name + ("-stopped" if report.get("stopped") else "")


def log_eval(report: dict, config: dict) -> str | None:
    import wandb
    run = wandb.init(project=os.environ.get("WANDB_PROJECT", "fomosavior"), entity=os.environ.get("WANDB_ENTITY"),
                     job_type="eval", config=config, name=run_name(report, config))
    run.summary.update(summarize(report))
    cols = ["id", "category", "expected", "got", "result", "error"]
    run.log({"items": wandb.Table(columns=cols, data=[[it.get(c) for c in cols] for it in report["items"]])})
    url = run.url
    if report.get("stopped"):
        run.finish(exit_code=1)   # listed as failed in W&B, not as a finished evaluation
    else:
        run.finish()
    return url
