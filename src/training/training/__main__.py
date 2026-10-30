"""Fine-tuning CLI (run from the repo root).

  python -m training split                       freeze train/validation/test: benchmark/splits/split_v1.json
  python -m training build [--trajectories PATH] Vertex tuning files from the train/validation splits: data/training/
  python -m training tune [--dry-run] [...]      Vertex AI supervised tuning job, tracked in W&B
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
    split = write(ROOT / "benchmark/record", Path(args.out))
    print(f"wrote {args.out}: {split['counts']}")
    return 0


def cmd_build(args) -> int:
    from .build_sft import build
    split = json.loads(Path(args.split).read_text(encoding="utf-8"))
    manifest = build(ROOT, split, Path(args.out), Path(args.trajectories) if args.trajectories else None)
    print(json.dumps({k: manifest[k] for k in ("files", "examples_by_source", "left_out_by_reason")}, indent=1))
    return 0


def cmd_tune(args) -> int:
    from .tune import main
    return main(args)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="training")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("split")
    s.add_argument("--out", default=str(SPLIT_FILE))
    s.set_defaults(fn=cmd_split)
    b = sub.add_parser("build")
    b.add_argument("--split", default=str(SPLIT_FILE))
    b.add_argument("--out", default=str(ROOT / "data/training"))
    b.add_argument("--trajectories", help="sft_trajectories_v1.jsonl (tool-calling, written to fc_*.jsonl)")
    b.set_defaults(fn=cmd_build)
    t = sub.add_parser("tune")
    t.add_argument("--data-dir", default=str(ROOT / "data/training"))
    t.add_argument("--base-model", default=os.environ.get("TUNING_BASE_MODEL", "gemini-2.5-flash"))
    t.add_argument("--epochs", type=int, default=3)
    t.add_argument("--lr-multiplier", type=float, default=1.0)
    t.add_argument("--adapter-size", type=int, choices=[1, 2, 4, 8, 16], default=4)
    t.add_argument("--location", default=os.environ.get("GCP_TUNING_LOCATION", "us-central1"))
    t.add_argument("--gcs-prefix", default=os.environ.get("TUNING_GCS_PREFIX", "gs://fomosavior-dvc-508704/training"))
    t.add_argument("--name", help="tuned model display name and W&B run name (default from the data hash)")
    t.add_argument("--dry-run", action="store_true", help="no GCP calls; W&B in offline mode")
    t.set_defaults(fn=cmd_tune)
    args = p.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
