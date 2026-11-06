"""Run one Vertex AI supervised tuning job on data/training/ and track it in Weights & Biases.

    python -m training tune --dry-run                    check files and config, log to W&B offline, no GCP calls
    python -m training tune                              upload, start the job, wait, log the result
    python -m training tune --base-model gemini-2.5-flash --epochs 3 --lr-multiplier 1.0 --adapter-size 4
    ... --endpoint-out PATH                              also write the tuned model's endpoint there (pipeline)

What goes to W&B (project $WANDB_PROJECT, default "fomosavior", job_type "train"):
  config    base model, hyperparameters, split version, example counts, sha256 of each data file
  artifact  the training and validation files themselves (type "dataset")
  history   job state while it runs; afterwards the loss/metric rows Vertex writes to the job's
            gcs_metrics_uri, one W&B step per row
  summary   tuned model and endpoint, Vertex's tuning_data_stats, final state, wall time

The base model must be one Vertex can tune. The agent itself runs gemini-3.8-flash, which is not tunable;
gemini-2.5-flash is the default here because it supports both supervised and preference (DPO-style)
tuning, so the later preference run starts from the same model. Credentials: Application Default
Credentials (your gcloud login, or a service account on Vertex AI); WANDB_API_KEY for W&B.
"""
from __future__ import annotations

import csv
import io
import json
import os
import time
from pathlib import Path

RUNNING = {"JOB_STATE_QUEUED", "JOB_STATE_PENDING", "JOB_STATE_RUNNING"}
ADAPTER = {1: "ADAPTER_SIZE_ONE", 2: "ADAPTER_SIZE_TWO", 4: "ADAPTER_SIZE_FOUR", 8: "ADAPTER_SIZE_EIGHT",
           16: "ADAPTER_SIZE_SIXTEEN"}


def job_config(display_name: str, epochs: int, lr_multiplier: float, adapter_size: int | None,
               validation_uri: str | None):
    from google.genai import types
    kw = {"tuned_model_display_name": display_name, "epoch_count": epochs, "learning_rate_multiplier": lr_multiplier}
    if adapter_size:
        kw["adapter_size"] = ADAPTER[adapter_size]
    if validation_uri:
        kw["validation_dataset"] = types.TuningValidationDataset(gcs_uri=validation_uri)
    return types.CreateTuningJobConfig(**kw)


def upload(paths: list[Path], gcs_prefix: str, project: str | None) -> dict[str, str]:
    from google.cloud import storage
    bucket_name, _, prefix = gcs_prefix.removeprefix("gs://").partition("/")
    bucket = storage.Client(project=project).bucket(bucket_name)
    uris = {}
    for p in paths:
        name = f"{prefix.rstrip('/')}/{p.name}".lstrip("/")
        bucket.blob(name).upload_from_filename(str(p))
        uris[p.name] = f"gs://{bucket_name}/{name}"
    return uris


def metric_rows(text: str) -> list[dict]:
    """Rows from a metrics file in JSONL, JSON or CSV form; keeps numeric fields only."""
    rows = []
    stripped = text.strip()
    if not stripped:
        return rows
    try:
        data = json.loads(stripped)
        rows = data if isinstance(data, list) else [data]
    except ValueError:
        try:
            rows = [json.loads(line) for line in stripped.splitlines() if line.strip()]
        except ValueError:
            rows = list(csv.DictReader(io.StringIO(stripped)))
    out = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        num = {}
        for k, v in r.items():
            try:
                num[k] = float(v)
            except (TypeError, ValueError):
                continue
        if num:
            out.append(num)
    return out


def log_gcs_metrics(run, uri: str, project: str | None) -> int:
    """Copy the metric files Vertex wrote under uri into the W&B run (history + raw files as an artifact)."""
    import wandb
    from google.cloud import storage
    bucket_name, _, prefix = uri.removeprefix("gs://").partition("/")
    client = storage.Client(project=project)
    art = wandb.Artifact("vertex-tuning-metrics", type="metrics")
    n = 0
    for blob in client.list_blobs(bucket_name, prefix=prefix):
        text = blob.download_as_text()
        with art.new_file(blob.name.rsplit("/", 1)[-1]) as f:
            f.write(text)
        for row in metric_rows(text):
            step = int(row.pop("step", n))
            run.log({f"vertex/{k}": v for k, v in row.items()}, step=step)
            n += 1
    run.log_artifact(art)
    return n


def main(args) -> int:
    import wandb
    from .credentials import load_wandb_key
    if not args.dry_run:
        load_wandb_key()
    data_dir = Path(args.data_dir)
    manifest = json.loads((data_dir / "manifest.json").read_text(encoding="utf-8"))
    train, valid = data_dir / "sft_train.jsonl", data_dir / "sft_validation.jsonl"
    if not train.exists():
        print(f"{train} is missing: run `python -m training build` first")
        return 1
    project = os.environ.get("GCP_PROJECT")
    name = args.name or f"fomo-sft-{manifest['split_version']}-{manifest['files']['sft_train.jsonl']['sha256'][:8]}"
    config = {"base_model": args.base_model, "epochs": args.epochs, "learning_rate_multiplier": args.lr_multiplier,
              "adapter_size": args.adapter_size, "split_version": manifest["split_version"],
              "files": manifest["files"], "examples_by_source": manifest["examples_by_source"],
              "location": args.location, "gcs_prefix": f"{args.gcs_prefix.rstrip('/')}/{name}"}
    run = wandb.init(project=os.environ.get("WANDB_PROJECT", "fomosavior"), entity=os.environ.get("WANDB_ENTITY"),
                     job_type="train", name=name, config=config, mode="offline" if args.dry_run else None)
    art = wandb.Artifact(f"sft-data-{manifest['split_version']}", type="dataset", metadata=manifest)
    for p in (train, valid, data_dir / "manifest.json"):
        if p.exists():
            art.add_file(str(p))
    run.log_artifact(art)
    if args.dry_run:
        cfg = job_config(name, args.epochs, args.lr_multiplier, args.adapter_size,
                         "gs://<bucket>/sft_validation.jsonl" if valid.exists() else None)
        print(json.dumps({"would_tune": args.base_model, "config": cfg.model_dump(exclude_none=True),
                          "train_examples": manifest["files"]["sft_train.jsonl"]["examples"]}, indent=1))
        run.finish()
        return 0

    from google import genai
    from google.genai import types
    uris = upload([p for p in (train, valid) if p.exists()], config["gcs_prefix"], project)
    client = genai.Client(vertexai=True, project=project, location=args.location)
    t0 = time.time()
    job = client.tunings.tune(base_model=args.base_model,
                              training_dataset=types.TuningDataset(gcs_uri=uris["sft_train.jsonl"]),
                              config=job_config(name, args.epochs, args.lr_multiplier, args.adapter_size,
                                                uris.get("sft_validation.jsonl")))
    run.summary["vertex_job"] = job.name
    print(f"started {job.name}")
    while str(job.state) in RUNNING or getattr(job.state, "name", "") in RUNNING:
        run.log({"job/running_minutes": (time.time() - t0) / 60})
        time.sleep(60)
        job = client.tunings.get(name=job.name)
    state = getattr(job.state, "name", str(job.state))
    run.summary.update({"state": state, "wall_minutes": round((time.time() - t0) / 60, 1)})
    if job.tuned_model:
        run.summary.update({"tuned_model": job.tuned_model.model, "tuned_endpoint": job.tuned_model.endpoint})
    if job.tuning_data_stats:
        run.summary["tuning_data_stats"] = job.tuning_data_stats.model_dump(exclude_none=True, mode="json")
    if job.error:
        run.summary["error"] = str(job.error)
    if getattr(job, "gcs_metrics_uri", None):
        run.summary["metric_rows"] = log_gcs_metrics(run, job.gcs_metrics_uri, project)
    run.finish()
    endpoint = job.tuned_model.endpoint if job.tuned_model else ""
    if getattr(args, "endpoint_out", None):   # pipeline step output: the next step evaluates this endpoint
        Path(args.endpoint_out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.endpoint_out).write_text(endpoint)
    print(f"{state}: {endpoint or 'no tuned model'}")
    return 0 if state == "JOB_STATE_SUCCEEDED" else 1
