"""Run one Vertex AI supervised tuning job on data/training/ and track it in Weights & Biases.

    python -m training tune --dry-run                    check files and config, log to W&B offline, no GCP calls
    python -m training tune                              upload, start the job, wait, log the result
    python -m training tune --base-model gemini-3.5-flash --epochs 3 --lr-multiplier 1.0 --adapter-size 4
    ... --endpoint-out PATH                              also write the tuned model's endpoint there (pipeline)

What goes to W&B (project $WANDB_PROJECT, default "fomosavior", job_type "train"):
  config    base model, hyperparameters, split version, example counts, sha256 of each data file,
            the training image and the code version (its tag) the run used
  artifact  the training and validation files themselves (type "dataset"); the full Vertex job record
            (type "tuning-record"); the loss curves as Vertex recorded them (type "metrics")
  history   two x-axes, so neither series is dropped: `job/minute` (job state every minute while it runs)
            and `vertex/step` (training and validation loss per step, read every minute from the Vertex
            TensorBoard behind the job's experiment, and once more at the end; each value logged once)
  summary   tuned model and endpoint, Vertex's tuning_data_stats, final state, wall time, console link

The same record is also written to disk next to the tuning files, as <gcs-prefix>/<run>/tuning_record.json:
the config, the job as Vertex returned it at the start and at the end, and every state change with its time.
It stays in the bucket even without W&B.

The base model must be one Vertex can tune. The agent itself runs gemini-3.8-flash, which is not tunable.
gemini-3.5-flash is the default: the strongest model Vertex can tune that is still supported (to May 2027 or
later; the 2.5 models retired on 2026-10-20), and it also supports reinforcement learning fine-tuning and
tuning checkpoints for a later run. It is tuned and served in the `us` multi-region. Credentials:
Application Default Credentials (your gcloud login, or a service account on Vertex AI); WANDB_API_KEY for W&B.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

RUNNING = {"JOB_STATE_QUEUED", "JOB_STATE_PENDING", "JOB_STATE_RUNNING"}
# a number W&B can plot for the state; the state name itself goes to the record
STATE_CODE = {"JOB_STATE_QUEUED": 1, "JOB_STATE_PENDING": 2, "JOB_STATE_RUNNING": 3, "JOB_STATE_SUCCEEDED": 4,
              "JOB_STATE_FAILED": -1, "JOB_STATE_CANCELLED": -2}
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


def new_series_points(series: dict[str, list[tuple[int, float]]], seen: set) -> list[dict]:
    """W&B points for the curve values not logged yet, one point per training step with every curve's value at
    that step. series maps a curve name (train_total_loss, eval_total_loss, ...) to its (step, value) pairs;
    seen holds the (curve, step) pairs already logged and is updated, so reading the curves again every minute
    logs each value exactly once."""
    by_step: dict[int, dict] = {}
    for name in sorted(series):
        for step, value in series[name]:
            if (name, step) in seen:
                continue
            seen.add((name, step))
            by_step.setdefault(step, {})[f"vertex/{name}"] = value
    return [{"vertex/step": step, **by_step[step]} for step in sorted(by_step)]


def find_metrics_uri(job_dump) -> str | None:
    """The job's gcsMetricsUri (Vertex writes the curves to this JSONL file for some models, e.g. the Gemini
    3.x tunings, instead of to an Experiment), found wherever it sits in the job record."""
    if isinstance(job_dump, dict):
        for k, v in job_dump.items():
            if k in ("gcsMetricsUri", "gcs_metrics_uri") and isinstance(v, str):
                return v
            found = find_metrics_uri(v)
            if found:
                return found
    elif isinstance(job_dump, list):
        for v in job_dump:
            found = find_metrics_uri(v)
            if found:
                return found
    return None


def parse_metrics_jsonl(text: str) -> dict[str, list[tuple[int, float]]]:
    """Curves from Vertex's metrics.json: one JSON object per line with step, metric_name, value."""
    curves: dict[str, list[tuple[int, float]]] = {}
    for line in text.splitlines():
        if not line.strip():
            continue
        rec = json.loads(line)
        curves.setdefault(rec["metric_name"].strip("/"), []).append((int(rec["step"]), float(rec["value"])))
    return curves


def read_metrics_file(uri: str, project: str | None = None) -> dict[str, list[tuple[int, float]]]:
    from google.cloud import storage
    bucket, _, name = uri.removeprefix("gs://").partition("/")
    return parse_metrics_jsonl(storage.Client(project=project).bucket(bucket).blob(name).download_as_text())


def job_curves(job, project: str | None = None) -> dict[str, list[tuple[int, float]]]:
    """Curves for a tuning job: the Experiment's TensorBoard if it has one, else the job's metrics file."""
    curves = {}
    if getattr(job, "experiment", None):
        curves = read_tuning_curves(job.experiment)
    if not curves:
        uri = find_metrics_uri(job.model_dump(mode="json", by_alias=True)) or find_metrics_uri(
            job.model_dump(mode="json"))
        if uri:
            curves = read_metrics_file(uri, project)
    return curves


def read_tuning_curves(experiment: str) -> dict[str, list[tuple[int, float]]]:
    """The curves Vertex has recorded so far for a tuning job, curve name -> [(step, value)].

    experiment is the job's `experiment` field (a Vertex AI Experiment). Vertex writes the training and
    validation loss there, into the experiment's backing TensorBoard, not to files in a bucket."""
    import google.auth
    from google.auth.transport.requests import AuthorizedSession
    creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    http = AuthorizedSession(creds)
    loc = experiment.split("/")[3]
    host = {"global": "aiplatform.googleapis.com"}.get(loc) or (
        f"aiplatform.{loc}.rep.googleapis.com" if loc in ("us", "eu") else f"{loc}-aiplatform.googleapis.com")
    api = f"https://{host}/v1/"

    def get(path: str) -> dict:
        r = http.get(api + path)
        r.raise_for_status()
        return r.json()

    tensorboard = get(experiment).get("metadata", {}).get("backing_tensorboard_resource")
    if not tensorboard:
        return {}
    curves = {}
    for tb_run in get(f"{tensorboard}/experiments/{experiment.rsplit('/', 1)[-1]}/runs").get("tensorboardRuns", []):
        for ts in get(f"{tb_run['name']}/timeSeries").get("tensorboardTimeSeries", []):
            values = get(f"{ts['name']}:read").get("timeSeriesData", {}).get("values", [])
            curves[ts["displayName"].strip("/")] = [(int(v.get("step", 0)), float(v["scalar"]["value"]))
                                                    for v in values if "scalar" in v]
    return curves


def console_url(job_name: str, project: str | None) -> str:
    """Link to the tuning job in the Cloud console, from projects/<n>/locations/<loc>/tuningJobs/<id>."""
    parts = job_name.split("/")
    loc, job_id = parts[3], parts[5]
    return (f"https://console.cloud.google.com/vertex-ai/generative/language/locations/{loc}"
            f"/tuning/tuningJob/{job_id}?project={project or parts[1]}")


def write_record(record: dict, gcs_prefix: str, project: str | None) -> str:
    """Write the run record as tuning_record.json under gcs_prefix and return its URI."""
    from google.cloud import storage
    bucket_name, _, prefix = gcs_prefix.removeprefix("gs://").partition("/")
    name = f"{prefix.rstrip('/')}/tuning_record.json".lstrip("/")
    storage.Client(project=project).bucket(bucket_name).blob(name).upload_from_string(
        json.dumps(record, indent=1, default=str), content_type="application/json")
    return f"gs://{bucket_name}/{name}"


def _dump(job) -> dict:
    return job.model_dump(mode="json", exclude_none=True) if hasattr(job, "model_dump") else {"repr": repr(job)}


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
              "location": args.location, "gcs_prefix": f"{args.gcs_prefix.rstrip('/')}/{name}",
              "image": os.environ.get("TRAINING_IMAGE", ""),
              "code_version": os.environ.get("TRAINING_IMAGE", "").rpartition(":")[2]}
    run = wandb.init(project=os.environ.get("WANDB_PROJECT", "fomosavior"), entity=os.environ.get("WANDB_ENTITY"),
                     job_type="train", name=name, config=config, mode="offline" if args.dry_run else None)
    # two x-axes: job state per minute, and Vertex's own training step; one shared step counter would drop
    # every metric row whose step is lower than the minutes already logged
    run.define_metric("job/minute")
    run.define_metric("job/*", step_metric="job/minute")
    run.define_metric("vertex/step")
    run.define_metric("vertex/*", step_metric="vertex/step")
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
    run.summary.update({"vertex_job": job.name, "vertex_console": console_url(job.name, project)})
    print(f"started {job.name}")
    print(f"  console: {run.summary['vertex_console']}")
    record = {"config": config, "data_uris": uris, "job_at_start": _dump(job), "timeline": []}
    seen, curves, last_state = set(), {}, None
    while True:
        state = getattr(job.state, "name", str(job.state))
        minute = round((time.time() - t0) / 60, 2)
        if state != last_state:
            record["timeline"].append({"minute": minute, "state": state,
                                       "at": time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime())})
            print(f"{minute:7.1f} min  {state}")
            last_state = state
        run.log({"job/minute": minute, "job/state": STATE_CODE.get(state, 0)})
        try:
            curves = job_curves(job, project) or curves
        except Exception as e:  # curves are optional while the job runs; the next minute retries
            print(f"curves not readable yet: {type(e).__name__}")
        for point in new_series_points(curves, seen):
            run.log(point)
        if state not in RUNNING:
            break
        time.sleep(60)
        job = client.tunings.get(name=job.name)

    run.summary.update({"state": state, "wall_minutes": round((time.time() - t0) / 60, 1), "curve_values": len(seen)})
    if job.tuned_model:
        run.summary.update({"tuned_model": job.tuned_model.model, "tuned_endpoint": job.tuned_model.endpoint})
    if job.tuning_data_stats:
        run.summary["tuning_data_stats"] = job.tuning_data_stats.model_dump(exclude_none=True, mode="json")
    if job.error:
        run.summary["error"] = str(job.error)
    if curves:
        log_curves_artifact(run, curves)
    record.update({"job_at_end": _dump(job), "final_state": state, "wall_minutes": run.summary["wall_minutes"],
                   "curve_values_logged": len(seen), "wandb_run": getattr(run, "url", None)})
    try:
        run.summary["record"] = write_record(record, config["gcs_prefix"], project)
    except Exception as e:  # the W&B artifact below still holds the record
        print(f"could not write tuning_record.json: {type(e).__name__}: {e}")
    job_art = wandb.Artifact(f"vertex-tuning-job-{name}", type="tuning-record")   # "job" is reserved by W&B
    with job_art.new_file("tuning_record.json") as f:
        f.write(json.dumps(record, indent=1, default=str))
    run.log_artifact(job_art)
    run.finish()
    endpoint = job.tuned_model.endpoint if job.tuned_model else ""
    if getattr(args, "endpoint_out", None):   # pipeline step output: the next step evaluates this endpoint
        Path(args.endpoint_out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.endpoint_out).write_text(endpoint)
    print(f"{state}: {endpoint or 'no tuned model'}")
    return 0 if state == "JOB_STATE_SUCCEEDED" else 1


def log_curves_artifact(run, curves: dict) -> None:
    import wandb
    art = wandb.Artifact("vertex-tuning-curves", type="metrics")
    with art.new_file("curves.json") as f:
        f.write(json.dumps(curves, indent=1))
    run.log_artifact(art)


def backfill(args) -> int:
    """Copy a tuning job's curves into an existing W&B run (for runs made before the tune step read them)."""
    import wandb
    from google import genai
    from .credentials import load_wandb_key
    load_wandb_key()
    project = os.environ.get("GCP_PROJECT")
    client = genai.Client(vertexai=True, project=project, location=args.location)
    name = args.job if "/" in args.job else f"projects/{project}/locations/{args.location}/tuningJobs/{args.job}"
    job = client.tunings.get(name=name)
    curves = job_curves(job, project)
    if not curves:
        print("no curves recorded for this job yet")
        return 1
    run = wandb.init(project=os.environ.get("WANDB_PROJECT", "fomosavior"), entity=os.environ.get("WANDB_ENTITY"),
                     id=args.wandb_run, resume="must")
    run.define_metric("vertex/step")
    run.define_metric("vertex/*", step_metric="vertex/step")
    points = new_series_points(curves, set())
    for point in points:
        run.log(point)
    log_curves_artifact(run, curves)
    run.finish()
    print(f"logged {len(points)} steps of {', '.join(sorted(curves))} to run {args.wandb_run}")
    return 0
