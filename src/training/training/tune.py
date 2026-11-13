"""Run one Vertex AI supervised tuning job on data/training/ and track it in Weights & Biases.

    python -m training tune --dry-run                    check files and config, log to W&B offline, no GCP calls
    python -m training tune                              upload, start the job, wait, log the result
    python -m training tune --base-model gemini-3.5-flash --epochs 3 --lr-multiplier 1.0 --adapter-size 4
    ... --endpoint-out PATH                              also write the tuned model's endpoint there (pipeline)

What goes to W&B (project $WANDB_PROJECT, default "fomosavior", job_type "train"):
  config    base model, hyperparameters, split version, example counts, sha256 of each data file,
            the training image and the code version (its tag) the run used
  artifact  the training and validation files themselves (type "dataset"); the log folder below with the full
            Vertex job record (type "tuning-record"); the loss curves (type "metrics")
  history   two x-axes, so neither series is dropped: `job/minute` (job state every minute while it runs)
            and `vertex/step` (training and validation loss per step, each value logged once; CurveTracker).
            Vertex keeps the curves in one of two places: the TensorBoard behind the job's `experiment`
            (older models) or the `gcs_metrics_uri` file metrics.json (gemini-3.5-flash); both are read every
            minute and, after the job ends, once a minute for up to 10 more minutes until nothing new arrives
  summary   tuned model and endpoint, Vertex's tuning_data_stats, final state, wall time, console link

  derived   vertex/<curve>_perplexity = exp(loss) for every loss curve, vertex/epoch from the step count,
            vertex/best_<eval loss> so far; summary: final and best values

Everything is also written to disk while the job runs, independent of W&B (RunLog), in --log-dir/<run>/:
  train.log          every line the step prints, with UTC time (state changes, curve values, errors)
  events.jsonl       one JSON object per event: config, upload, job start, each state change, each curve
                     point with its derived values, the end
  curves.json        the curves as read (at the end), names as logged to W&B without the vertex/ prefix
  vertex_metrics.json the raw metrics.json from Vertex (gemini-3.5-flash), copied whenever it changes
  tuning_record.json the config, the job as Vertex returned it at the start and at the end, the timeline;
                     written before anything that talks to W&B, right after --endpoint-out
After every minute the folder is copied to <gcs-prefix>/<run>/logs/ in the bucket, so a pipeline container
that stops loses at most a minute; at the end the folder also goes to W&B (artifact type "tuning-record").

The base model must be one Vertex can tune. The agent itself runs gemini-3.8-flash, which is not tunable.
gemini-3.5-flash is the default: the strongest model Vertex can tune that is still supported (to May 2027 or
later; the 2.5 models retired on 2026-10-20), and it also supports reinforcement learning fine-tuning and
tuning checkpoints for a later run. It is tuned and served in the `us` multi-region. Credentials:
Application Default Credentials (your gcloud login, or a service account on Vertex AI); WANDB_API_KEY for W&B.
"""
from __future__ import annotations

import json
import math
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


class RunLog:
    """The run's own record on disk (see the module docstring): readable lines and JSON events, appended as they
    happen, and copied to the bucket by sync()."""

    def __init__(self, folder: Path, gcs_prefix: str | None = None, project: str | None = None):
        self.folder, self.gcs_prefix, self.project = folder, gcs_prefix, project
        folder.mkdir(parents=True, exist_ok=True)
        self.text = folder / "train.log"
        self.events = folder / "events.jsonl"

    @staticmethod
    def _now() -> str:
        return time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime())

    def line(self, msg: str) -> None:
        print(msg, flush=True)
        with self.text.open("a", encoding="utf-8") as f:
            f.write(f"{self._now()}Z  {msg}\n")

    def event(self, kind: str, **data) -> None:
        with self.events.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"at": self._now(), "event": kind, **data}, default=str) + "\n")

    def write(self, name: str, obj) -> Path:
        path = self.folder / name
        path.write_text(json.dumps(obj, indent=1, default=str), encoding="utf-8")
        return path

    def sync(self) -> str | None:
        """Copy the folder to <gcs_prefix>/logs/; a failed copy is noted and retried at the next sync."""
        if not self.gcs_prefix:
            return None
        try:
            upload(sorted(p for p in self.folder.iterdir() if p.is_file()), f"{self.gcs_prefix}/logs", self.project)
            return f"{self.gcs_prefix}/logs/"
        except Exception as e:
            with self.text.open("a", encoding="utf-8") as f:
                f.write(f"{self._now()}Z  could not copy the logs to the bucket: {type(e).__name__}: {e}\n")
            return None


def with_derived(point: dict, steps_per_epoch: float | None, best: dict) -> dict:
    """A curve point plus what W&B should also plot: perplexity (exp of each loss), the epoch the step is in, and
    the best validation loss so far (best is updated)."""
    out = dict(point)
    for k, v in point.items():
        if k.startswith("vertex/") and k.endswith("loss") and isinstance(v, (int, float)):
            out[k[:-len("loss")] + "perplexity"] = math.exp(min(v, 50.0))
    if steps_per_epoch:
        out["vertex/epoch"] = round(point["vertex/step"] / steps_per_epoch, 3)
    for k, v in point.items():
        if k.startswith(("vertex/eval", "vertex/valid")) and k.endswith("loss") and isinstance(v, (int, float)):
            best[k] = min(best.get(k, v), v)
            out["vertex/best_" + k[len("vertex/"):]] = best[k]
    return out


def steps_per_epoch(job, epochs: int | None) -> float | None:
    """Training steps per epoch: Vertex's tuning_step_count / epochs, else examples / batch size when Vertex reports
    both; None when neither is known (then no vertex/epoch is logged rather than a guessed one)."""
    stats = getattr(job, "tuning_data_stats", None)
    sup = getattr(stats, "supervised_tuning_data_stats", None) if stats else None
    total = getattr(sup, "tuning_step_count", None) if sup else None
    if total and epochs:
        return int(total) / epochs
    hp = getattr(getattr(job, "supervised_tuning_spec", None), "hyper_parameters", None)
    batch = getattr(hp, "batch_size", None) if hp else None
    examples = getattr(sup, "tuning_dataset_example_count", None) if sup else None
    if batch and examples:
        return math.ceil(int(examples) / int(batch))
    return None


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


def read_metrics_text(uri: str, project: str | None) -> str | None:
    """The job's metrics.json as text; None while Vertex has not written it."""
    from google.cloud import storage
    bucket_name, _, name = uri.removeprefix("gs://").partition("/")
    blob = storage.Client(project=project).bucket(bucket_name).blob(name)
    if not blob.exists():
        return None
    return blob.download_as_text()


def parse_metrics_text(text: str) -> dict[str, list[tuple[int, float]]]:
    """Curves from the metrics.json of a gemini-3.5-flash tuning job, which Vertex writes when the job ends: one
    JSON object per line, {"step": 1, "wall_time_seconds": ..., "metric_name": "/train_total_loss", "value": 1.57}.
    Curve names drop the leading "/": train_total_loss, eval_total_loss, train_fraction_of_correct_next_step_preds,
    ... A line without those fields is skipped (the raw file is kept, see CurveTracker)."""
    curves: dict[str, dict[int, float]] = {}
    for line in text.splitlines():
        try:
            r = json.loads(line)
            curves.setdefault(r["metric_name"].strip("/"), {})[int(r["step"])] = float(r["value"])
        except (json.JSONDecodeError, KeyError, TypeError, ValueError, AttributeError):
            continue
    return {name: sorted(points.items()) for name, points in curves.items()}


def read_metrics_file(uri: str, project: str | None) -> dict[str, list[tuple[int, float]]]:
    """The curves in the job's metrics.json; {} while Vertex has not written it yet."""
    text = read_metrics_text(uri, project)
    return parse_metrics_text(text) if text else {}


def read_curves(job, project: str | None) -> dict[str, list[tuple[int, float]]]:
    """Loss curves of a tuning job wherever Vertex keeps them: older models record them in a Vertex AI Experiment
    (job.experiment), gemini-3.5-flash in a metrics.json file (job.gcs_metrics_uri)."""
    if getattr(job, "experiment", None):
        return read_tuning_curves(job.experiment)
    if getattr(job, "gcs_metrics_uri", None):
        return read_metrics_file(job.gcs_metrics_uri, project)
    return {}


class CurveTracker:
    """Reads a tuning job's curves and logs every new value exactly once, to W&B (vertex/* against vertex/step,
    with the derived values) and to the RunLog. The tune step and `curves --watch` both use it.

    Where the curves are: job.experiment (older models: a Vertex AI Experiment) or job.gcs_metrics_uri
    (gemini-3.5-flash: a metrics.json file). The raw metrics.json is copied into the RunLog folder whenever it
    changes, so the numbers are kept even if its layout ever stops matching parse_metrics_text. "No source yet",
    "file not written yet" and "nothing parsed" go to train.log once; a failed read is logged each time."""

    def __init__(self, run, log: RunLog, project: str | None, epochs: int | None):
        self.run, self.log, self.project, self.epochs = run, log, project, epochs
        self.seen: set = set()
        self.best: dict = {}
        self.last: dict = {}
        self.curves: dict = {}
        self.raw: str | None = None
        self.source: str | None = None
        self._noted: set = set()

    def _note(self, key: str, msg: str) -> None:
        if key not in self._noted:
            self._noted.add(key)
            self.log.line(msg)

    def poll(self, job) -> int:
        """Read the curves once and log the new values; returns how many new steps were logged."""
        try:
            if getattr(job, "experiment", None):
                self.source = f"experiment {job.experiment}"
                curves = read_tuning_curves(job.experiment)
            elif getattr(job, "gcs_metrics_uri", None):
                self.source = job.gcs_metrics_uri
                text = read_metrics_text(job.gcs_metrics_uri, self.project)
                if text is None:
                    self._note("no-file", f"curves: {job.gcs_metrics_uri} not written yet (checked every minute)")
                    return 0
                if text != self.raw:
                    self.raw = text
                    (self.log.folder / "vertex_metrics.json").write_text(text, encoding="utf-8")
                curves = parse_metrics_text(text)
                if not curves:
                    self._note("unparsed", "WARNING curves: metrics.json has no lines with step, metric_name and "
                                           "value; the raw file is kept as vertex_metrics.json in the log folder")
            else:
                self._note("no-source", "curves: the job has no experiment or metrics file yet")
                return 0
        except Exception as e:   # a failed read never stops the run; the next poll retries
            self.log.line(f"curves not readable now: {type(e).__name__}: {e}")
            return 0
        if curves:
            if not self.curves:
                self.log.line(f"curves found in {self.source}: {', '.join(sorted(curves))}")
            self.curves = curves
        spe = steps_per_epoch(job, self.epochs)
        ended = getattr(getattr(job, "state", None), "name", "") == "JOB_STATE_SUCCEEDED"
        if spe is None and ended and self.epochs and self.curves:   # a finished job's file holds every step
            spe = max(st for pts in self.curves.values() for st, _ in pts) / self.epochs
        points = new_series_points(self.curves, self.seen)
        for point in points:
            point = with_derived(point, spe, self.best)
            self.run.log(point)
            self.log.event("curve_point", **point)
            if point["vertex/step"] >= self.last.get("vertex/step", point["vertex/step"]):   # final = latest step
                self.last.update(point)
            self.log.line(f"  step {point['vertex/step']:>5}  " + "  ".join(
                f"{k[len('vertex/'):]}={v:.4f}" for k, v in point.items() if k != "vertex/step" and isinstance(v, float)))
        return len(points)

    def drain(self, client, job, wait_minutes: int = 10, sleep=time.sleep):
        """After the job has ended (the caller has just polled): Vertex can write the last values, or the whole
        metrics.json, a little later. Wait a minute and poll again, until a poll after the first curves brings
        nothing new, for at most wait_minutes."""
        for _ in range(wait_minutes):
            sleep(60)
            try:
                job = client.tunings.get(name=job.name)
            except Exception as e:
                self.log.line(f"could not refresh the job: {type(e).__name__}: {e}")
            if self.poll(job) == 0 and self.curves:
                break
        return job

    def summary(self) -> dict:
        out = {"curve_values": len(self.seen), "curve_names": sorted(self.curves), "curve_source": self.source,
               "curves_status": "ok" if self.seen else "none",
               **{f"final/{k[len('vertex/'):]}": v for k, v in self.last.items() if k != "vertex/step"},
               **{f"best/{k[len('vertex/'):]}": v for k, v in self.best.items()}}
        return out

    def save(self) -> None:
        """curves.json in the log folder and as a W&B artifact; a loud line in train.log when there are none."""
        if self.curves:
            self.log.write("curves.json", self.curves)
            log_curves_artifact(self.run, self.curves)
        else:
            self.log.line("WARNING no loss curves were found for this job (source: "
                          f"{self.source or 'none'}); once Vertex has them: python -m training curves --job <job> "
                          "--wandb-run <this run id>")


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
    log = RunLog(Path(args.log_dir) / name, None if args.dry_run else config["gcs_prefix"], project)
    log.line(f"run {name}: {args.base_model}, {args.epochs} epochs, lr x{args.lr_multiplier}, adapter {args.adapter_size}")
    log.line(f"  train {manifest['files']['sft_train.jsonl']['examples']} examples, sha256 "
             f"{manifest['files']['sft_train.jsonl']['sha256'][:12]}; logs in {log.folder}")
    log.event("config", config=config, manifest=manifest)
    run = wandb.init(project=os.environ.get("WANDB_PROJECT", "fomosavior"), entity=os.environ.get("WANDB_ENTITY"),
                     job_type="train", name=name, config=config, mode="offline" if args.dry_run else None)
    log.line(f"  W&B run: {getattr(run, 'url', None) or 'offline'}")
    log.event("wandb", url=getattr(run, "url", None), id=getattr(run, "id", None))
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
        dry = {"would_tune": args.base_model, "config": cfg.model_dump(exclude_none=True),
               "train_examples": manifest["files"]["sft_train.jsonl"]["examples"]}
        log.line(json.dumps(dry, indent=1))
        log.event("dry_run", **dry)
        run.finish()
        return 0

    from google import genai
    from google.genai import types
    uris = upload([p for p in (train, valid) if p.exists()], config["gcs_prefix"], project)
    log.line(f"uploaded {', '.join(uris.values())}")
    log.event("uploaded", uris=uris)
    client = genai.Client(vertexai=True, project=project, location=args.location)
    t0 = time.time()
    job = client.tunings.tune(base_model=args.base_model,
                              training_dataset=types.TuningDataset(gcs_uri=uris["sft_train.jsonl"]),
                              config=job_config(name, args.epochs, args.lr_multiplier, args.adapter_size,
                                                uris.get("sft_validation.jsonl")))
    run.summary.update({"vertex_job": job.name, "vertex_console": console_url(job.name, project)})
    log.line(f"started {job.name}")
    log.line(f"  console: {run.summary['vertex_console']}")
    log.event("job_started", job=_dump(job))
    record = {"config": config, "data_uris": uris, "job_at_start": _dump(job), "timeline": []}
    tracker, last_state, failed_refreshes = CurveTracker(run, log, project, args.epochs), None, 0
    while True:
        state = getattr(job.state, "name", str(job.state))
        minute = round((time.time() - t0) / 60, 2)
        if state != last_state:
            record["timeline"].append({"minute": minute, "state": state,
                                       "at": time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime())})
            log.line(f"{minute:7.1f} min  {state}")
            log.event("state", minute=minute, state=state)
            last_state = state
        run.log({"job/minute": minute, "job/state": STATE_CODE.get(state, 0)})
        tracker.poll(job)
        log.sync()
        if state not in RUNNING:
            break
        time.sleep(60)
        try:
            job = client.tunings.get(name=job.name)
            failed_refreshes = 0
        except Exception as e:   # one failed status call must not end the step while the job runs on
            failed_refreshes += 1
            log.line(f"could not refresh the job ({failed_refreshes} in a row): {type(e).__name__}: {e}")
            if failed_refreshes >= 30:
                state = "STATUS_UNAVAILABLE"
                log.line("no job status for 30 minutes: stopping the step; the job may still finish on Vertex")
                break

    job = tracker.drain(client, job)
    # the next pipeline step needs the endpoint and the record matters most: write both before anything that
    # talks to W&B or the bucket can fail
    endpoint = job.tuned_model.endpoint if job.tuned_model else ""
    if getattr(args, "endpoint_out", None):   # pipeline step output: the next step evaluates this endpoint
        Path(args.endpoint_out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.endpoint_out).write_text(endpoint)
    record.update({"job_at_end": _dump(job), "final_state": state, "wall_minutes": round((time.time() - t0) / 60, 1),
                   "curves": tracker.summary(), "wandb_run": getattr(run, "url", None),
                   "wandb_run_id": getattr(run, "id", None)})
    log.write("tuning_record.json", record)
    log.sync()
    try:
        finish_run(run, log, tracker, job, record, state, name, config["gcs_prefix"], project)
    except Exception as e:   # W&B or the bucket failed: the endpoint and the record on disk are already written
        log.line(f"WARNING could not finish the W&B run: {type(e).__name__}: {e}")
    log.sync()
    log.line(f"{state}: {endpoint or 'no tuned model'}")
    log.sync()
    return 0 if state == "JOB_STATE_SUCCEEDED" else 1


def finish_run(run, log: RunLog, tracker: CurveTracker, job, record: dict, state: str, name: str,
               gcs_prefix: str, project: str | None) -> None:
    """The end of the tune step's W&B run: summary, curves, the record in the bucket, the log folder as an
    artifact."""
    import wandb
    run.summary.update({"state": state, "wall_minutes": record["wall_minutes"], **tracker.summary()})
    if job.tuned_model:
        run.summary.update({"tuned_model": job.tuned_model.model, "tuned_endpoint": job.tuned_model.endpoint})
    if job.tuning_data_stats:
        run.summary["tuning_data_stats"] = job.tuning_data_stats.model_dump(exclude_none=True, mode="json")
    if job.error:
        run.summary["error"] = str(job.error)
    tracker.save()
    try:
        run.summary["record"] = write_record(record, gcs_prefix, project)
    except Exception as e:  # the copy on disk and the W&B artifact below still hold the record
        log.line(f"could not write tuning_record.json to the bucket: {type(e).__name__}: {e}")
    log.line(f"{state} after {record['wall_minutes']} min; {len(tracker.seen)} curve steps; "
             f"tuned endpoint: {job.tuned_model.endpoint if job.tuned_model else 'none'}")
    log.event("end", state=state, summary={k: v for k, v in dict(run.summary).items() if not k.startswith("_")})
    run.summary["logs"] = log.sync() or str(log.folder)
    job_art = wandb.Artifact(f"vertex-tuning-job-{name}", type="tuning-record")   # "job" is reserved by W&B
    for p in sorted(log.folder.iterdir()):   # train.log, events.jsonl, curves.json, tuning_record.json, ...
        if p.is_file():
            job_art.add_file(str(p))
    run.log_artifact(job_art)
    run.finish()


def log_curves_artifact(run, curves: dict) -> None:
    import wandb
    art = wandb.Artifact("vertex-tuning-curves", type="metrics")
    with art.new_file("curves.json") as f:
        f.write(json.dumps(curves, indent=1))
    run.log_artifact(art)


def watch(args, client, job, project) -> int:
    """Follow a running tuning job from outside the pipeline: every minute, log the new curve points (with the
    derived values) to a W&B run of their own and to a RunLog folder, until the job ends."""
    import wandb
    name = f"{job.tuned_model_display_name or job.name.rsplit('/', 1)[-1]}-loss"
    log = RunLog(Path(args.log_dir) / name)
    run = wandb.init(project=os.environ.get("WANDB_PROJECT", "fomosavior"), entity=os.environ.get("WANDB_ENTITY"),
                     job_type="train-curves", name=name,
                     config={"vertex_job": job.name, "base_model": job.base_model,
                             "train_run": getattr(args, "wandb_run", None)})
    run.define_metric("vertex/step")
    run.define_metric("vertex/*", step_metric="vertex/step")
    log.line(f"watching {job.name} ({job.base_model}); W&B run {getattr(run, 'url', None)}; logs in {log.folder}")
    hp = getattr(getattr(job, "supervised_tuning_spec", None), "hyper_parameters", None)
    tracker, last_state = CurveTracker(run, log, project, getattr(hp, "epoch_count", None) or args.epochs), None
    while True:
        state = getattr(job.state, "name", str(job.state))
        if state != last_state:
            log.line(f"state {state}")
            log.event("state", state=state)
            last_state = state
        tracker.poll(job)
        if state not in RUNNING:
            break
        time.sleep(60)
        try:
            job = client.tunings.get(name=job.name)
        except Exception as e:
            log.line(f"could not refresh the job: {type(e).__name__}: {e}")
    job = tracker.drain(client, job)
    tracker.save()
    run.summary.update({"state": state, **tracker.summary()})
    log.write("tuning_job_at_end.json", _dump(job))
    log.line(f"{state}: {len(tracker.seen)} curve steps logged")
    run.finish()
    return 0 if tracker.seen else 1


def backfill(args) -> int:
    """Copy a tuning job's curves into an existing W&B run (for runs made before the tune step read them), or with
    --watch follow a running job live (see watch)."""
    import wandb
    from google import genai
    from .credentials import load_wandb_key
    load_wandb_key()
    project = os.environ.get("GCP_PROJECT")
    client = genai.Client(vertexai=True, project=project, location=args.location)
    name = args.job if "/" in args.job else f"projects/{project}/locations/{args.location}/tuningJobs/{args.job}"
    job = client.tunings.get(name=name)
    if getattr(args, "watch", False):
        return watch(args, client, job, project)
    if not args.wandb_run:
        print("--wandb-run is needed without --watch")
        return 1
    curves = read_curves(job, project)
    if not curves:
        print("no curves recorded for this job yet")
        return 1
    run = wandb.init(project=os.environ.get("WANDB_PROJECT", "fomosavior"), entity=os.environ.get("WANDB_ENTITY"),
                     id=args.wandb_run, resume="must")
    run.define_metric("vertex/step")
    run.define_metric("vertex/*", step_metric="vertex/step")
    hp = getattr(getattr(job, "supervised_tuning_spec", None), "hyper_parameters", None)
    epochs = int(getattr(hp, "epoch_count", None) or getattr(args, "epochs", None) or 0)
    spe = steps_per_epoch(job, epochs) or (max(st for pts in curves.values() for st, _ in pts) / epochs
                                           if epochs else None)   # a finished job: every step is in the file
    best = {}
    points = [with_derived(p, spe, best) for p in new_series_points(curves, set())]
    last: dict = {}
    for point in points:
        run.log(point)
        last.update(point)
    run.summary.update({"curve_values": len(points), "curve_names": sorted(curves), "curves_status": "ok",
                        "curve_source": getattr(job, "gcs_metrics_uri", None) or getattr(job, "experiment", None),
                        **{f"final/{k[len('vertex/'):]}": v for k, v in last.items() if k != "vertex/step"},
                        **{f"best/{k[len('vertex/'):]}": v for k, v in best.items()}})
    log_curves_artifact(run, curves)
    run.finish()
    print(f"logged {len(points)} steps of {', '.join(sorted(curves))} to run {args.wandb_run}")
    return 0
