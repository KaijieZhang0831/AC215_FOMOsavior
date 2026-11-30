"""Fine-tuning CLI (run from the repo root).

  python -m training split                       freeze train/validation/test: benchmark/splits/split_v1.json
  python -m training evidence --snapshot DIR      re-run the benchmark's evidence SQL: benchmark/query_results/
  python -m training build [--trajectories PATH] Vertex tuning files from the train/validation splits: data/training/
  python -m training tune [--dry-run] [...]      Vertex AI supervised tuning job, tracked in W&B
  python -m training curves --job J --wandb-run R   copy a finished tuning job's loss curves into a W&B run
  python -m training curves --job J --watch          follow a running job's curves live in a new W&B run
  python -m training evaluate [--answer-model M]  test split on the frozen snapshot, M writes the answers
  python -m training pipeline compile | run       the Vertex AI pipeline of all of the above (pipeline.py)
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]   # repo root (src/training/training/__main__.py)
SPLIT_FILE = ROOT / "benchmark/splits/split_v1.json"


def cmd_split(args) -> int:
    from .split import write
    split = write(ROOT / "benchmark/questions", Path(args.out))
    print(f"wrote {args.out}: {split['counts']}")
    return 0


def cmd_evidence(args) -> int:
    from .evidence import out_for, write
    out = out_for(Path(args.bench))
    data = write(Path(args.bench), Path(args.snapshot), ROOT / out)
    print(f"wrote {out}: {len(data['items'])} items; results that differ from the benchmark: {data['mismatched']}")
    return 0


def cmd_build(args) -> int:
    from .build_sft import build
    split = json.loads(Path(args.split).read_text(encoding="utf-8"))
    manifest = build(ROOT, split, Path(args.out), Path(args.trajectories) if args.trajectories else None)
    print(json.dumps({k: manifest[k] for k in ("files", "examples_by_source", "left_out_by_reason")}, indent=1))
    return 0


def cmd_curves(args) -> int:
    from .tune import backfill
    return backfill(args)


def cmd_tune(args) -> int:
    from .tune import main
    return main(args)


def cmd_evaluate(args) -> int:
    from .evaluate import main
    return main(args)


def cmd_pipeline(args) -> int:
    from . import pipeline as pl
    image = args.image or pl.IMAGE
    spec = pl.compile_pipeline(Path(args.out), image)
    print(f"compiled {spec} (image {image})")
    if args.action == "run":
        params = {"base_model": args.base_model, "epochs": args.epochs, "lr_multiplier": args.lr_multiplier,
                  "adapter_size": args.adapter_size}
        print(f"submitted: {pl.submit(spec, params, cache=not args.no_cache)}")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="training")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("split")
    s.add_argument("--out", default=str(SPLIT_FILE))
    s.set_defaults(fn=cmd_split)
    v = sub.add_parser("evidence")
    v.add_argument("--snapshot", required=True, help="folder with the frozen fomo.duckdb and docs.duckdb")
    v.add_argument("--bench", default=str(ROOT / "benchmark/questions/questions_ms3.json"),
                   help="questions_ms3.json (default) or questions_ms3_multiturn.json; each has its own results file")
    v.set_defaults(fn=cmd_evidence)
    b = sub.add_parser("build")
    b.add_argument("--split", default=str(SPLIT_FILE))
    b.add_argument("--out", default=str(ROOT / "data/training"))
    b.add_argument("--trajectories", help="sft_trajectories_v1.jsonl (tool-calling, written to fc_*.jsonl)")
    b.set_defaults(fn=cmd_build)
    t = sub.add_parser("tune")
    t.add_argument("--data-dir", default=str(ROOT / "data/training"))
    t.add_argument("--base-model", default=os.environ.get("TUNING_BASE_MODEL", "gemini-3.5-flash"))
    t.add_argument("--epochs", type=int, default=3)
    t.add_argument("--lr-multiplier", type=float, default=1.0)
    t.add_argument("--adapter-size", type=int, choices=[1, 2, 4, 8, 16], default=4)
    t.add_argument("--location", default=os.environ.get("GCP_TUNING_LOCATION", "us"),
                   help="where the tuning job runs and the tuned model is served (us multi-region)")
    t.add_argument("--gcs-prefix", default=os.environ.get("TUNING_GCS_PREFIX", "gs://fomosavior-dvc-508704/training"))
    t.add_argument("--name", help="tuned model display name and W&B run name (default from the data hash)")
    t.add_argument("--dry-run", action="store_true", help="no GCP calls; W&B in offline mode")
    t.add_argument("--endpoint-out", help="write the tuned model's endpoint to this file (pipeline output)")
    t.add_argument("--log-dir", default=str(ROOT / "data/training_runs"),
                   help="train.log, events.jsonl, curves and the job record of each run go to <log-dir>/<run>/")
    t.set_defaults(fn=cmd_tune)
    c = sub.add_parser("curves", help="a tuning job's loss curves into W&B: into an existing run, or live (--watch)")
    c.add_argument("--job", required=True, help="tuning job id or full name")
    c.add_argument("--wandb-run", help="without --watch: the W&B run id (last part of its URL) to copy every curve "
                                       "value into (values already there are logged again); with --watch: only noted "
                                       "in the new run's config as the train run it belongs to")
    c.add_argument("--watch", action="store_true",
                   help="follow a running job: log new points every minute to a new W&B run <tuned name>-loss")
    c.add_argument("--epochs", type=int, default=0, help="for vertex/epoch if the job does not report it")
    c.add_argument("--log-dir", default=str(ROOT / "data/training_runs"))
    c.add_argument("--location", default="us")
    c.set_defaults(fn=cmd_curves)
    e = sub.add_parser("evaluate")
    e.add_argument("--answer-model", default="", help="model or tuned endpoint for the answer step (default: LLM_MODEL)")
    e.add_argument("--answer-location", default="", help="its location, e.g. us for a tuned endpoint")
    e.add_argument("--retriever", default="corpus", choices=["none", "corpus", "http", "hybrid"],
                   help="the agent's retriever for this run (default: keyword search over the snapshot)")
    e.add_argument("--retriever-url", default="", help="the retrieval service, for --retriever http or hybrid")
    e.add_argument("--bench", default=str(ROOT / "benchmark/questions/questions_ms3.json"))
    e.add_argument("--split", choices=["train", "validation", "test"], default="test")
    e.add_argument("--serving", default=os.environ.get("FOMO_SERVING", "gs://fomosavior-dvc-508704/serving"), help="published data versions")
    e.add_argument("--data-dir", default=str(ROOT / "data/eval_snapshot"), help="where the snapshot is copied")
    e.add_argument("--no-fetch", action="store_true", help="the snapshot is already in --data-dir")
    e.add_argument("--no-wandb", action="store_true")
    e.add_argument("--report-out", help="also write the report to this path (pipeline output)")
    e.add_argument("--limit", type=int, help="smoke run: only the first N questions of the split")
    e.add_argument("--max-llm-calls", type=int, help="stop the run when N model calls have been sent")
    e.set_defaults(fn=cmd_evaluate)
    pp = sub.add_parser("pipeline")
    pp.add_argument("action", choices=["compile", "run"])
    pp.add_argument("--out", default=str(ROOT / "src/training/pipeline.yaml"))
    pp.add_argument("--image", default=os.environ.get("TRAINING_IMAGE") or None)
    pp.add_argument("--base-model", default="gemini-3.5-flash")
    pp.add_argument("--epochs", type=int, default=3)
    pp.add_argument("--lr-multiplier", type=float, default=1.0)
    pp.add_argument("--adapter-size", type=int, choices=[1, 2, 4, 8, 16], default=4)
    pp.add_argument("--no-cache", action="store_true", help="rerun every step (tune never uses the cache)")
    pp.set_defaults(fn=cmd_pipeline)
    args = p.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
