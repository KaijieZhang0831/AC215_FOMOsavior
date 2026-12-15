"""Retraining trigger and deployment decision for the answer model (Milestone 5: automated retraining, and only
models that meet the thresholds are deployed).

    python -m training.retrain check  [--record PATH] [--json]
    python -m training.retrain decide --champion REPORT --challenger REPORT [... one pair per run]
                                      [--endpoint TUNED_ENDPOINT] [--out decision.json]

`check` answers "is retraining due?" without starting anything. It rebuilds the tuning files offline, exactly
as the pipeline's first step does (`python -m training build`: the train and validation questions, their
evidence results on the frozen snapshot, and the agent's answer prompt), and compares their sha256 with the
files the last tuning run used (benchmark/evaluation/last_tuning.json). New or changed questions, new evidence
results, a new data version or a changed answer prompt all change the files, so one comparison covers both
triggers, new data and new code. Exit code 0: up to date. Exit code 10: retraining is due, and the plan is
printed. Exit code 2: no record to compare with.

`decide` runs the promotion gate (training/gate.py) on evaluation reports that already exist and writes the
decision: keep the deployed answer model, or promote the tuned one (and which endpoint). Exit code 0 means
promote, 1 means keep, so a deployment step can act on it.

Neither command calls a model, starts a pipeline or a tuning job, reads the cloud, or changes a deployment.
The plan `check` prints is for a person who is authorised to run it; no workflow runs it (team rules for
Milestone 5: no live training or evaluation in CI/CD, no model calls during development).
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

from . import build_sft, gate

ROOT = Path(__file__).resolve().parents[3]
SPLIT_FILE = ROOT / "benchmark/splits/split_v1.json"
RECORD = ROOT / "benchmark/evaluation/last_tuning.json"
DUE = 10          # exit code of `check` when retraining is due

PLAN = [
    "build the training image for this commit: scripts/run_pipeline.sh build",
    "run the pipeline: scripts/run_pipeline.sh run (build_data -> tune -> evaluate tuned, base and deployed)",
    "gate the result: python -m training.retrain decide --champion <deployed report> --challenger <tuned report>"
    " (two runs, one pair each)",
    "deploy only on exit code 0, by setting the answer model to the tuned endpoint (the deployment's model setting)",
    "record the new run: update benchmark/evaluation/last_tuning.json",
]


def current_inputs(root: Path = ROOT, split_file: Path | None = None) -> dict:
    """The tuning files as the pipeline's first step would build them now, built in a temporary folder."""
    split = json.loads((split_file or root / "benchmark/splits/split_v1.json").read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory() as tmp:
        manifest = build_sft.build(root, split, Path(tmp))
    return {"split_version": manifest["split_version"],
            "data_version": manifest.get("evidence", {}).get("data_version"),
            "files": {name: {"sha256": f["sha256"], "examples": f["examples"]}
                      for name, f in manifest["files"].items()}}


def changes(last: dict, now: dict) -> list[str]:
    """Why the inputs differ from the last tuning run's; empty when they are the same."""
    why = []
    for key, label in (("split_version", "split"), ("data_version", "data version of the evidence")):
        if last.get(key) != now.get(key):
            why.append(f"{label}: {last.get(key)} -> {now.get(key)}")
    old, new = last.get("files", {}), now.get("files", {})
    for name in sorted(set(old) | set(new)):
        if name not in new:
            why.append(f"{name}: no longer built")
        elif name not in old:
            why.append(f"{name}: new ({new[name]['examples']} examples)")
        elif old[name]["sha256"] != new[name]["sha256"]:
            why.append(f"{name}: content changed ({old[name]['examples']} -> {new[name]['examples']} examples, "
                       f"sha256 {old[name]['sha256'][:8]} -> {new[name]['sha256'][:8]})")
    return why


def check(record: Path = RECORD, root: Path = ROOT, as_json: bool = False) -> int:
    if not record.exists():
        print(f"no record of a tuning run at {record}: nothing to compare with")
        return 2
    last = json.loads(record.read_text(encoding="utf-8"))
    now = current_inputs(root)
    why = changes(last, now)
    if as_json:
        print(json.dumps({"retrain_due": bool(why), "reasons": why, "last_run": last.get("run"),
                          "now": now, "plan": PLAN if why else []}, indent=1))
    else:
        print(f"last tuning run: {last.get('run')} ({last.get('date')}, code {last.get('code_version')})")
        for name, f in now["files"].items():
            print(f"  now: {name}  {f['examples']} examples  sha256 {f['sha256'][:12]}")
        if not why:
            print("up to date: the tuning files are the ones the last run used; no retraining is due")
        else:
            print("retraining is due:")
            print("".join(f"  - {w}\n" for w in why), end="")
            print("plan (not started by this command; for an authorised person to run):")
            print("".join(f"  {i}. {step}\n" for i, step in enumerate(PLAN, 1)), end="")
    return DUE if why else 0


def decide(champions: list[str], challengers: list[str], endpoint: str | None = None, out: str | None = None,
           names: list[str] | None = None, lenient: bool = False, exit_zero: bool = False) -> int:
    if len(champions) != len(challengers):
        raise ValueError("give one challenger report per champion report")
    names = names or [f"run{i + 1}" for i in range(len(champions))]
    runs = [gate.compare(gate.load(a), gate.load(b), name=n, lenient=lenient)
            for a, b, n in zip(champions, challengers, names)]
    promote, overall = gate.decide(runs)
    print(gate.report(runs))
    decision = {
        "promote": promote,
        "criteria": overall,
        "runs": [{"name": r.name, "checks": r.checks} for r in runs],
        "answer_model": endpoint if promote else None,
        "action": (f"set the deployment's answer model (LLM_ANSWER_MODEL) to {endpoint}" if promote and endpoint
                   else "promote: set the deployment's answer model to the tuned endpoint" if promote
                   else "keep the deployed answer model; change nothing"),
    }
    if out:
        Path(out).write_text(json.dumps(decision, indent=1) + "\n", encoding="utf-8")
    return 0 if promote or exit_zero else 1


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m training.retrain", description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check", help="is retraining due? (offline, starts nothing)")
    c.add_argument("--record", default=str(RECORD))
    c.add_argument("--json", action="store_true")
    d = sub.add_parser("decide", help="promotion gate on existing reports; writes the deployment decision")
    d.add_argument("--champion", action="append", required=True)
    d.add_argument("--challenger", action="append", required=True)
    d.add_argument("--name", action="append")
    d.add_argument("--endpoint", help="the tuned model's endpoint, set as the answer model if promoted")
    d.add_argument("--out", help="write the decision as JSON")
    d.add_argument("--lenient", action="store_true")
    d.add_argument("--exit-zero", action="store_true",
                   help="exit 0 for keep too (the pipeline's gate step): the decision is in --out, not the exit code")
    args = p.parse_args(argv)
    if args.cmd == "check":
        return check(Path(args.record), as_json=args.json)
    return decide(args.champion, args.challenger, args.endpoint, args.out, args.name, args.lenient, args.exit_zero)


if __name__ == "__main__":
    sys.exit(main())
