"""Where tune.py reads and writes outside the process (GCS, the Vertex TensorBoard, W&B) and the `curves` command
(watch, backfill), all against fakes; offline, nothing sleeps."""
import json
import sys
import types
from pathlib import Path

import pytest

from training import tune

DATA = Path(__file__).resolve().parent / "data"
SAMPLE = (DATA / "vertex_metrics_sample.jsonl").read_text(encoding="utf-8")


class FakeStorage:
    """google.cloud.storage.Client: blobs live in a dict, uploads are recorded."""

    def __init__(self, blobs=None):
        self.blobs, self.uploads, self.projects = dict(blobs or {}), [], []

    def Client(self, project=None):
        self.projects.append(project)
        return self

    def bucket(self, name):
        store = self

        class Blob:
            def __init__(self, blob_name):
                self.key = f"{name}/{blob_name}"

            def exists(self):
                return self.key in store.blobs

            def download_as_text(self):
                return store.blobs[self.key]

            def upload_from_filename(self, path):
                store.uploads.append((self.key, path))

        return types.SimpleNamespace(blob=Blob)


@pytest.fixture
def storage(monkeypatch):
    from google.cloud import storage as real
    fake = FakeStorage()
    monkeypatch.setattr(real, "Client", fake.Client)
    return fake


class FakeRun:
    def __init__(self, **kw):
        self.init, self.logged, self.metrics, self.artifacts = kw, [], [], []
        self.summary, self.finished, self.url, self.id = {}, False, "https://wandb/run/1", "r1"

    def define_metric(self, name, step_metric=None):
        self.metrics.append((name, step_metric))

    def log(self, d):
        self.logged.append(d)

    def log_artifact(self, art):
        self.artifacts.append(art)

    def finish(self):
        self.finished = True


class FakeArtifact:
    def __init__(self, name, type):
        self.name, self.type, self.files, self.new = name, type, [], {}

    def add_file(self, path):
        self.files.append(Path(path).name)

    def new_file(self, name):
        art = self

        class Writer:
            def __enter__(self):
                return self

            def write(self, text):
                art.new[name] = text

            def __exit__(self, *exc):
                return False

        return Writer()


@pytest.fixture
def wandb(monkeypatch):
    """A wandb module whose runs stay in memory (`import wandb` inside tune.py gets this one)."""
    fake = types.ModuleType("wandb")
    fake.runs = []
    fake.init = lambda **kw: fake.runs.append(FakeRun(**kw)) or fake.runs[-1]
    fake.Artifact = FakeArtifact
    monkeypatch.setitem(sys.modules, "wandb", fake)
    return fake


@pytest.fixture
def no_sleep(monkeypatch):
    """Every sleep in tune.py, including CurveTracker.drain's default argument, returns at once."""
    slept = []
    monkeypatch.setattr(tune.time, "sleep", slept.append)
    monkeypatch.setattr(tune.CurveTracker.drain, "__defaults__", (10, slept.append))
    return slept


def _job(state="JOB_STATE_SUCCEEDED", **kw):
    base = dict(name="projects/p/locations/us/tuningJobs/9", state=types.SimpleNamespace(name=state),
                experiment=None, gcs_metrics_uri="gs://b/metrics.json", tuning_data_stats=None,
                supervised_tuning_spec=None, tuned_model_display_name="fomo-sft", base_model="gemini-3.5-flash")
    return types.SimpleNamespace(**{**base, **kw})


def _client(*jobs):
    """client.tunings.get returns the given jobs in turn, then the last one again."""
    seen, queue = [], list(jobs)

    def get(name):
        seen.append(name)
        return queue.pop(0) if len(queue) > 1 else queue[0]

    return types.SimpleNamespace(tunings=types.SimpleNamespace(get=get), seen=seen)


def test_upload_puts_each_file_under_the_prefix(tmp_path, storage):
    a, b = tmp_path / "sft_train.jsonl", tmp_path / "sft_validation.jsonl"
    a.write_text("{}\n")
    b.write_text("{}\n")
    uris = tune.upload([a, b], "gs://bkt/training/run1/", "proj")
    assert uris == {"sft_train.jsonl": "gs://bkt/training/run1/sft_train.jsonl",
                    "sft_validation.jsonl": "gs://bkt/training/run1/sft_validation.jsonl"}
    assert storage.uploads == [("bkt/training/run1/sft_train.jsonl", str(a)),
                               ("bkt/training/run1/sft_validation.jsonl", str(b))]
    assert storage.projects == ["proj"]
    assert tune.upload([a], "gs://bkt", None) == {"sft_train.jsonl": "gs://bkt/sft_train.jsonl"}


def test_metrics_file_is_none_until_vertex_writes_it(storage):
    assert tune.read_metrics_text("gs://b/run/metrics.json", "proj") is None
    assert tune.read_metrics_file("gs://b/run/metrics.json", "proj") == {}
    storage.blobs["b/run/metrics.json"] = SAMPLE
    assert tune.read_metrics_text("gs://b/run/metrics.json", "proj") == SAMPLE
    curves = tune.read_metrics_file("gs://b/run/metrics.json", "proj")
    assert curves == tune.parse_metrics_text(SAMPLE) and curves["eval_total_loss"][0] == (1, 1.5554006099700928)


def test_tuning_curves_are_read_from_the_experiments_tensorboard(monkeypatch):
    import google.auth
    from google.auth.transport import requests as auth_requests
    exp = "projects/p/locations/us/metadataStores/default/contexts/exp-1"
    tb = "projects/p/locations/us/tensorboards/5"
    api = "https://aiplatform.us.rep.googleapis.com/v1/"
    pages = {
        exp: {"metadata": {"backing_tensorboard_resource": tb}},
        f"{tb}/experiments/exp-1/runs": {"tensorboardRuns": [{"name": f"{tb}/experiments/exp-1/runs/r"}]},
        f"{tb}/experiments/exp-1/runs/r/timeSeries": {"tensorboardTimeSeries": [
            {"name": "ts1", "displayName": "/train_total_loss"}, {"name": "ts2", "displayName": "eval_total_loss"}]},
        "ts1:read": {"timeSeriesData": {"values": [{"step": "1", "scalar": {"value": 2.0}}, {"step": "2"},
                                                   {"scalar": {"value": 1.5}}]}},
        "ts2:read": {},
    }
    asked = []

    class Session:
        def __init__(self, creds):
            assert creds == "creds"

        def get(self, url):
            asked.append(url)
            body = pages[url.removeprefix(api)]
            return types.SimpleNamespace(raise_for_status=lambda: None, json=lambda: body)

    monkeypatch.setattr(google.auth, "default", lambda scopes: ("creds", "p"))
    monkeypatch.setattr(auth_requests, "AuthorizedSession", Session)
    assert tune.read_tuning_curves(exp) == {"train_total_loss": [(1, 2.0), (0, 1.5)], "eval_total_loss": []}
    assert all(u.startswith(api) for u in asked) and len(asked) == 5
    pages[exp] = {"metadata": {}}   # an experiment without a TensorBoard has no curves
    assert tune.read_tuning_curves(exp) == {}


def test_read_curves_follows_where_the_job_keeps_them(monkeypatch):
    monkeypatch.setattr(tune, "read_tuning_curves", lambda experiment: {"from": [(1, float(len(experiment)))]})
    monkeypatch.setattr(tune, "read_metrics_file", lambda uri, project: {"file": [(1, 1.0)]} if project == "p" else {})
    assert tune.read_curves(_job(experiment="exp"), "p") == {"from": [(1, 3.0)]}
    assert tune.read_curves(_job(), "p") == {"file": [(1, 1.0)]}
    assert tune.read_curves(_job(gcs_metrics_uri=None), "p") == {}


def test_watch_follows_the_job_until_it_ends_and_logs_every_curve_point(tmp_path, monkeypatch, wandb, no_sleep):
    monkeypatch.setattr(tune, "read_metrics_text", lambda uri, project: SAMPLE)
    client = _client(_job())
    args = types.SimpleNamespace(log_dir=str(tmp_path), epochs=2, wandb_run="train-run")
    assert tune.watch(args, client, _job("JOB_STATE_RUNNING"), "p") == 0
    run = wandb.runs[0]
    assert run.init["name"] == "fomo-sft-loss" and run.init["config"]["train_run"] == "train-run"
    assert [p["vertex/step"] for p in run.logged] == [1, 2, 3]   # each step once, though the file was read 3 times
    assert run.summary["state"] == "JOB_STATE_SUCCEEDED" and run.summary["curves_status"] == "ok" and run.finished
    assert run.artifacts[0].type == "metrics"
    folder = tmp_path / "fomo-sft-loss"
    assert {"train.log", "events.jsonl", "curves.json", "vertex_metrics.json", "tuning_job_at_end.json"} <= {
        p.name for p in folder.iterdir()}
    assert "state JOB_STATE_RUNNING" in (folder / "train.log").read_text(encoding="utf-8")
    assert no_sleep == [60, 60] and client.seen == [_job().name, _job().name]


def test_watch_returns_1_when_no_curve_ever_arrives(tmp_path, monkeypatch, wandb, no_sleep):
    monkeypatch.setattr(tune, "read_metrics_text", lambda uri, project: None)
    args = types.SimpleNamespace(log_dir=str(tmp_path), epochs=0, wandb_run=None)
    assert tune.watch(args, _client(_job()), _job(tuned_model_display_name=None), None) == 1
    assert wandb.runs[0].summary["curves_status"] == "none" and len(no_sleep) == 10   # drain waited its 10 minutes


def _curves_args(**kw):
    return types.SimpleNamespace(**{"location": "us", "job": "9", "watch": False, "wandb_run": "r1", "epochs": 0,
                                    "log_dir": "unused", **kw})


@pytest.fixture
def vertex(monkeypatch):
    """genai.Client returning a client whose tunings.get gives one finished job; the W&B key is not looked up."""
    from google import genai
    client = _client(_job())
    monkeypatch.setattr(genai, "Client", lambda **kw: client)
    monkeypatch.setenv("GCP_PROJECT", "proj")
    monkeypatch.delenv("WANDB_API_KEY_SECRET", raising=False)
    return client


def test_backfill_copies_the_curves_into_the_existing_run(monkeypatch, wandb, vertex, capsys):
    monkeypatch.setattr(tune, "read_metrics_text", lambda uri, project: SAMPLE)
    assert tune.backfill(_curves_args(epochs=3)) == 0
    assert vertex.seen == ["projects/proj/locations/us/tuningJobs/9"]
    run = wandb.runs[0]
    assert run.init["id"] == "r1" and run.init["resume"] == "must" and run.finished
    assert [p["vertex/step"] for p in run.logged] == [1, 2, 3] and run.logged[2]["vertex/epoch"] == 3.0
    assert run.summary["curve_values"] == 3 and run.summary["curve_source"] == "gs://b/metrics.json"
    assert run.summary["best/eval_total_loss"] == min(v for _, v in tune.parse_metrics_text(SAMPLE)["eval_total_loss"])
    assert json.loads(run.artifacts[0].new["curves.json"]) == json.loads(json.dumps(tune.parse_metrics_text(SAMPLE)))
    assert "logged 3 steps" in capsys.readouterr().out


def test_backfill_needs_a_run_and_curves(monkeypatch, wandb, vertex, capsys):
    assert tune.backfill(_curves_args(wandb_run=None, job="projects/x/locations/us/tuningJobs/1")) == 1
    assert vertex.seen == ["projects/x/locations/us/tuningJobs/1"]   # a full job name is used as given
    monkeypatch.setattr(tune, "read_metrics_text", lambda uri, project: None)
    assert tune.backfill(_curves_args()) == 1
    out = capsys.readouterr().out
    assert "--wandb-run is needed" in out and "no curves recorded" in out and wandb.runs == []


def test_backfill_with_watch_hands_over_to_watch(monkeypatch, vertex):
    seen = {}
    monkeypatch.setattr(tune, "watch", lambda args, client, job, project: seen.update(job=job.name, project=project) or 5)
    assert tune.backfill(_curves_args(watch=True)) == 5
    assert seen == {"job": _job().name, "project": "proj"}
