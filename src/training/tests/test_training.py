"""Split rules, Vertex tuning file format and the tuning job config; offline, no GCP or W&B calls."""
import json
from pathlib import Path

import pytest

from training import split as sp
from training.build_sft import answer_prompt, build, check, missing_facts, norm
from training.tune import RunLog, console_url, job_config, new_series_points, with_derived

ROOT = Path(__file__).resolve().parents[3]
RECORD = ROOT / "benchmark/questions"


def test_split_is_frozen_and_matches_the_committed_file():
    fresh = sp.assign(RECORD)
    committed = json.loads((ROOT / "benchmark/splits/split_v1.json").read_text(encoding="utf-8"))
    assert fresh["assignments"] == committed["assignments"], "rerun `python -m training split` after changing questions"
    assert sp.assign(RECORD) == fresh   # deterministic


def test_team_sets_are_test_only_and_groups_never_straddle_splits():
    s = sp.assign(RECORD)
    for name in sp.TEST_ONLY:
        for q in json.loads((RECORD / name).read_text(encoding="utf-8"))["questions"]:
            assert s["assignments"][q["id"]] == "test"
    by_group = {}
    for qid, g in s["groups"].items():
        by_group.setdefault(g, set()).add(s["assignments"][qid])
    assert all(len(v) == 1 for v in by_group.values())


def test_group_comes_from_the_project_or_area_in_the_sql():
    assert sp.group_of({"id": "x", "evidence_sql": ["... WHERE repo_name IN ('B/two', 'a/one')"]}) == "repo:a/one"
    assert sp.group_of({"id": "x", "evidence_sql": ["... WHERE area='rl-embodied'"]}) == "area:rl-embodied"
    assert sp.group_of({"id": "x", "evidence_sql": []}) == "id:x"


def test_built_files_are_valid_and_hold_no_test_question(tmp_path):
    s = sp.assign(RECORD)
    manifest = build(ROOT, s, tmp_path)
    test_texts = {norm(q["question"]) for p in RECORD.glob("questions_*.json")
                  for q in json.loads(p.read_text(encoding="utf-8"))["questions"] if s["assignments"][q["id"]] == "test"}
    for name in ("sft_train.jsonl", "sft_validation.jsonl"):
        rows = [json.loads(line) for line in (tmp_path / name).read_text(encoding="utf-8").splitlines()]
        assert len(rows) == manifest["files"][name]["examples"] > 0
        for ex in rows:
            check(ex)
            assert set(ex) == {"contents"}   # the agent sends no system instruction
            prompt, reply = (c["parts"][0]["text"] for c in ex["contents"])
            assert prompt.startswith("TASK: answer") and set(json.loads(reply)) == {"answer"}
            question = prompt.split("Question: ", 1)[1].split("\nDefinition used: ")[0]
            assert norm(question) not in test_texts
    assert manifest["examples_by_source"].keys() == {"kaijie_cc/train", "kaijie_cc/validation",
                                                      "kaijie_cc_multiturn/train", "kaijie_cc_multiturn/validation"}
    # both kinds of conversation reach the tuning files: users ask single questions and follow-ups
    assert {k.split("/")[1] for k in manifest["turns_by_split"]} == {"single_turn", "multi_turn"}


Q = {"id": "x", "question": "Which Rust databases lead?", "expected_behavior": "answer",
     "definitions": {"lead": "stars_30d"}, "window": {"start": "2026-09-28", "end": "2026-10-28"},
     "key_facts": [{"fact": "a/one gained 1,200", "value": 1200, "sql_index": 0}]}
ONE = {"sql": "SELECT repo_name, stars_30d FROM repo_trends", "columns": ["repo_name", "stars_30d"],
       "rows": [["a/one", 1200], ["b/two", 40]], "n_rows": 2, "sha_ok": True}


def test_single_query_prompt_is_exactly_what_the_agent_sends():
    from agent import prompts
    sent = prompts.answer(Q["question"], "lead: stars_30d; window 2026-09-28 to 2026-10-28", ONE["sql"],
                          ONE["columns"], ONE["rows"], False, [])
    assert answer_prompt(Q, {"queries": [ONE], "docs": []}) == sent
    assert missing_facts(Q, sent) == []


def test_several_queries_and_documents_share_one_prompt():
    two = {**ONE, "sql": "SELECT count(*) AS n FROM repo_trends", "columns": ["n"], "rows": [[2]], "n_rows": 2}
    doc = {"doc_id": "gh_readme:1", "doc_type": "readme", "repo_name": "a/one", "title": "README", "text": "fast"}
    text = answer_prompt({**Q, "expected_behavior": "partial"}, {"queries": [ONE, two], "docs": [doc]})
    assert "[1] SELECT repo_name" in text and "[2] 2 rows, columns: n\n- n=2" in text
    assert "[gh_readme:1] (readme, a/one) fast" in text and "Say clearly what the data cannot tell" in text
    assert missing_facts({"key_facts": [{"fact": "f", "value": 999}]}, text) == ["f"]


def test_job_config():
    cfg = job_config("run", 3, 1.0, 4, "gs://b/v.jsonl")
    assert cfg.epoch_count == 3 and cfg.adapter_size.value == "ADAPTER_SIZE_FOUR"
    assert cfg.validation_dataset.gcs_uri == "gs://b/v.jsonl"


def test_evaluate_pins_the_snapshot_and_routes_only_the_answer_step(monkeypatch, tmp_path):
    import os
    import agent.__main__ as agent_cli
    import agent.fetch_data as fetch_data
    from training.__main__ import main
    seen = {}
    monkeypatch.setattr(fetch_data, "fetch", lambda prefix, db, corpus, version=None: seen.update(version=version) or version)
    monkeypatch.setattr(agent_cli, "main", lambda argv: seen.update(argv=argv, env={
        k: os.environ.get(k) for k in ("LLM_ANSWER_MODEL", "GCP_ANSWER_LOCATION", "FOMO_RETRIEVER")}) or 0)
    for k in ("LLM_ANSWER_MODEL", "GCP_ANSWER_LOCATION", "FOMO_DB_PATH", "FOMO_CORPUS_DIR", "FOMO_RETRIEVER"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.chdir(tmp_path)   # evaluate changes into the repo root; this restores the test's directory
    assert main(["evaluate", "--answer-model", "projects/p/locations/us-central1/endpoints/1",
                 "--answer-location", "us-central1", "--data-dir", str(tmp_path), "--no-wandb"]) == 0
    assert seen["version"] == "fa1124059b1db141"   # the snapshot the agent-written benchmark was checked on
    assert seen["argv"][:2] == ["evaluate", "--agent"] and "--judge" in seen["argv"] and "--wandb" not in seen["argv"]
    assert seen["argv"][seen["argv"].index("--split") + 1] == "test"
    assert seen["env"] == {"LLM_ANSWER_MODEL": "projects/p/locations/us-central1/endpoints/1",
                           "GCP_ANSWER_LOCATION": "us-central1", "FOMO_RETRIEVER": "corpus"}


def test_pipeline_compiles_with_tuning_before_the_tuned_evaluation(tmp_path):
    import pytest
    pytest.importorskip("kfp")
    import yaml
    from training.pipeline import compile_pipeline
    spec = yaml.safe_load(compile_pipeline(tmp_path / "p.yaml", image="example/training:t").read_text())
    tasks = spec["root"]["dag"]["tasks"]
    assert set(tasks) == {"build-data", "tune", "evaluate", "evaluate-2", "evaluate-3", "gate"}
    assert tasks["tune"]["dependentTasks"] == ["build-data"] and tasks["evaluate-3"]["dependentTasks"] == ["tune"]
    assert "dependentTasks" not in tasks["evaluate"] and "dependentTasks" not in tasks["evaluate-2"]  # run during tuning
    assert tasks["tune"]["cachingOptions"] == {}   # never cached: a cached tune would report an old job
    # the promotion gate runs on the deployed and the tuned reports of this run, with the tuned endpoint
    assert sorted(tasks["gate"]["dependentTasks"]) == ["evaluate", "evaluate-3", "tune"]
    gate_in = tasks["gate"]["inputs"]
    assert gate_in["artifacts"]["champion"]["taskOutputArtifact"]["producerTask"] == "evaluate"
    assert gate_in["artifacts"]["challenger"]["taskOutputArtifact"]["producerTask"] == "evaluate-3"
    assert gate_in["parameters"]["endpoint"]["taskOutputParameter"]["producerTask"] == "tune"
    gate_cmd = [e for e in spec["deploymentSpec"]["executors"].values() if "training.retrain" in e["container"]["command"]]
    assert len(gate_cmd) == 1 and "--exit-zero" in gate_cmd[0]["container"]["args"]
    images = {e["container"]["image"] for e in spec["deploymentSpec"]["executors"].values()}
    assert images == {"example/training:t"}
    assert "WANDB_API_KEY" not in json.dumps([e["container"].get("env") for e in spec["deploymentSpec"]["executors"].values()]).replace("WANDB_API_KEY_SECRET", "")


def test_curve_values_are_logged_once_per_step_on_their_own_axis():
    seen = set()
    first = {"train_total_loss": [(10, 0.9), (20, 0.7)], "eval_total_loss": [(20, 0.8)]}
    assert new_series_points(first, seen) == [{"vertex/step": 10, "vertex/train_total_loss": 0.9},
                                              {"vertex/step": 20, "vertex/eval_total_loss": 0.8,
                                               "vertex/train_total_loss": 0.7}]
    # the next poll sees the curve grown by one value: only the new value is logged
    grown = {**first, "train_total_loss": first["train_total_loss"] + [(30, 0.5)]}
    assert new_series_points(grown, seen) == [{"vertex/step": 30, "vertex/train_total_loss": 0.5}]
    assert new_series_points(grown, seen) == []


def test_console_url_points_at_the_tuning_job():
    url = console_url("projects/123/locations/us-central1/tuningJobs/456", "ac215-508704")
    assert url.endswith("/locations/us-central1/tuning/tuningJob/456?project=ac215-508704")


def test_pipeline_passes_the_image_to_every_step(tmp_path):
    import yaml
    from training.pipeline import compile_pipeline
    spec = yaml.safe_load(compile_pipeline(tmp_path / "p.yaml", image="reg/training:abc123").read_text())
    envs = [e for ex in spec["deploymentSpec"]["executors"].values() for e in ex["container"].get("env", [])]
    assert {"name": "TRAINING_IMAGE", "value": "reg/training:abc123"} in envs


def test_a_follow_up_prompt_carries_the_conversation_like_the_agents_session():
    from agent import prompts
    from agent.memory import Turn
    from training.build_sft import text_key
    hist = [{"question": "what's hot in mlops?", "behavior": "answer", "answer": "FreeToken leads.",
             "definition": "stars_30d"}]
    mt = {**Q, "question": "and for inference?", "history": hist}
    sent = prompts.answer("and for inference?", "lead: stars_30d; window 2026-09-28 to 2026-10-28", ONE["sql"],
                          ONE["columns"], ONE["rows"], False, [],
                          history=[Turn("what's hot in mlops?", "answer", "FreeToken leads.", definition="stars_30d")])
    assert answer_prompt(mt, {"queries": [ONE], "docs": []}) == sent
    assert "Conversation so far" in sent and "Conversation so far" not in answer_prompt(Q, {"queries": [ONE], "docs": []})
    # the same short follow-up after a different first question is a different question
    assert text_key(mt) != text_key({**mt, "history": [{**hist[0], "question": "what's hot in rust?"}]})
    assert text_key(Q) == norm(Q["question"])


def test_a_conversation_is_grouped_by_the_sql_of_all_its_turns():
    q = {"id": "kmt_1", "evidence_sql": ["... WHERE area='llm-inference'"],
         "history": [{"evidence_sql": ["... WHERE repo_name = 'a/one'"]}]}
    assert sp.group_of(q) == "repo:a/one"


def test_curve_points_get_perplexity_epoch_and_best_validation_loss():
    best = {}
    p = with_derived({"vertex/step": 20, "vertex/train_total_loss": 1.0, "vertex/eval_total_loss": 2.0}, 10, best)
    assert abs(p["vertex/train_total_perplexity"] - 2.71828) < 1e-4 and p["vertex/epoch"] == 2.0
    assert p["vertex/best_eval_total_loss"] == 2.0
    p = with_derived({"vertex/step": 30, "vertex/eval_total_loss": 2.5}, None, best)
    assert p["vertex/best_eval_total_loss"] == 2.0 and "vertex/epoch" not in p


def test_the_run_log_is_written_to_disk_as_it_happens(tmp_path):
    log = RunLog(tmp_path / "run1")
    log.line("started job")
    log.event("curve_point", **{"vertex/step": 1, "vertex/train_total_loss": 0.5})
    log.write("curves.json", {"train_total_loss": [[1, 0.5]]})
    assert "started job" in (tmp_path / "run1/train.log").read_text(encoding="utf-8")
    ev = [json.loads(line) for line in (tmp_path / "run1/events.jsonl").read_text(encoding="utf-8").splitlines()]
    assert ev[0]["event"] == "curve_point" and ev[0]["vertex/train_total_loss"] == 0.5
    assert log.sync() is None   # no bucket: stays local


def test_no_tuning_example_contains_text_the_content_filter_flags(tmp_path):
    from agent.content_filter import flagged
    s = json.loads((ROOT / "benchmark/splits/split_v1.json").read_text(encoding="utf-8"))
    manifest = build(ROOT, s, tmp_path)
    for f in tmp_path.glob("sft_*.jsonl"):
        assert not any(flagged(line) for line in f.read_text(encoding="utf-8").splitlines())
    assert not any("sensitive" in x["reason"] for x in manifest["left_out"])   # the prompt filter already caught all


def test_curves_are_read_from_the_metrics_file_vertex_writes():
    from training.tune import parse_metrics_text
    raw = (ROOT / "src/training/tests/data/vertex_metrics_sample.jsonl").read_text(encoding="utf-8")
    curves = parse_metrics_text(raw)
    assert sorted(curves) == ["eval_fraction_of_correct_next_step_preds", "eval_num_predictions", "eval_total_loss",
                              "train_fraction_of_correct_next_step_preds", "train_num_predictions", "train_total_loss"]
    assert curves["eval_total_loss"][0] == (1, 1.5554006099700928)
    assert parse_metrics_text("not json\n{}\n") == {}


class _Run:
    def __init__(self):
        self.logged = []

    def log(self, d):
        self.logged.append(d)


class _Job:
    def __init__(self, uri, name="projects/p/locations/us/tuningJobs/1"):
        self.experiment, self.gcs_metrics_uri, self.name = None, uri, name
        self.tuning_data_stats = self.supervised_tuning_spec = None


def test_the_tracker_logs_each_value_once_keeps_the_raw_file_and_waits_for_late_values(tmp_path, monkeypatch):
    from training import tune
    line = '{{"step": {}, "metric_name": "/{}", "value": {}}}'.format
    texts = iter([None, line(1, "train_total_loss", 2.0),
                  "\n".join([line(1, "train_total_loss", 2.0), line(2, "train_total_loss", 1.0),
                             line(2, "eval_total_loss", 1.5)])])
    current = {"t": None}

    def fake_read(uri, project):
        try:
            current["t"] = next(texts)
        except StopIteration:
            pass
        return current["t"]

    monkeypatch.setattr(tune, "read_metrics_text", fake_read)
    run, log = _Run(), RunLog(tmp_path / "r")
    tr = tune.CurveTracker(run, log, None, 2)
    job = _Job("gs://b/metrics.json")
    assert tr.poll(job) == 0 and "not written yet" in (tmp_path / "r/train.log").read_text(encoding="utf-8")
    assert tr.poll(job) == 1
    client = type("C", (), {"tunings": type("T", (), {"get": staticmethod(lambda name: job)})()})()
    tr.drain(client, job, wait_minutes=5, sleep=lambda s: None)   # the late step 2 arrives after the job ended
    assert tr.summary()["final/train_total_loss"] == 1.0
    steps = [d["vertex/step"] for d in run.logged]
    assert steps == [1, 2] and run.logged[1]["vertex/best_eval_total_loss"] == 1.5
    assert "vertex/train_total_perplexity" in run.logged[0]
    assert (tmp_path / "r/vertex_metrics.json").exists()
    assert tr.summary()["curves_status"] == "ok" and tr.summary()["best/eval_total_loss"] == 1.5


def test_the_tracker_says_loudly_when_a_job_has_no_curves(tmp_path, monkeypatch):
    from training import tune
    monkeypatch.setattr(tune, "read_metrics_text", lambda uri, project: '{"unknown": "layout"}\n')
    run, log = _Run(), RunLog(tmp_path / "r")
    tr = tune.CurveTracker(run, log, None, 2)
    assert tr.poll(_Job("gs://b/metrics.json")) == 0
    tr.save()
    text = (tmp_path / "r/train.log").read_text(encoding="utf-8")
    assert "WARNING curves" in text and "WARNING no loss curves" in text
    assert tr.summary()["curves_status"] == "none" and (tmp_path / "r/vertex_metrics.json").exists()



@pytest.mark.parametrize("wandb_fails", [False, True])
def test_the_tune_step_writes_the_endpoint_and_record_even_if_wandb_fails_at_the_end(tmp_path, monkeypatch, wandb_fails):
    """The whole tune step against a fake Vertex: a succeeded job whose metrics.json appears; W&B offline and its
    final calls failing must not cost the pipeline the endpoint or the record."""
    import types as pytypes
    from google import genai
    from training import tune
    monkeypatch.setenv("WANDB_MODE", "offline")
    monkeypatch.setenv("WANDB_DIR", str(tmp_path))
    monkeypatch.delenv("WANDB_API_KEY_SECRET", raising=False)
    data = tmp_path / "data"
    s = json.loads((ROOT / "benchmark/splits/split_v1.json").read_text(encoding="utf-8"))
    build(ROOT, s, data)
    state = pytypes.SimpleNamespace(name="JOB_STATE_SUCCEEDED")
    job = pytypes.SimpleNamespace(name="projects/1/locations/us/tuningJobs/9", state=state, experiment=None,
                                  gcs_metrics_uri="gs://b/metrics.json", tuning_data_stats=None,
                                  supervised_tuning_spec=None, error=None,
                                  tuned_model=pytypes.SimpleNamespace(model="m", endpoint="projects/1/endpoints/7"))
    tunings = pytypes.SimpleNamespace(tune=lambda **kw: job, get=lambda name: job)
    monkeypatch.setattr(genai, "Client", lambda **kw: pytypes.SimpleNamespace(tunings=tunings))
    monkeypatch.setattr(tune, "upload", lambda paths, prefix, project: {p.name: f"gs://b/{p.name}" for p in paths})
    monkeypatch.setattr(tune, "read_metrics_text",
                        lambda uri, project: '{"step": 1, "metric_name": "/train_total_loss", "value": 1.0}\n')
    monkeypatch.setattr(tune.time, "sleep", lambda s: None)

    def broken(*a, **kw):
        raise RuntimeError("W&B is down")
    if wandb_fails:
        monkeypatch.setattr(tune, "finish_run", broken)
    args = pytypes.SimpleNamespace(data_dir=str(data), base_model="gemini-3.5-flash", epochs=2, lr_multiplier=1.0,
                                   adapter_size=4, location="us", gcs_prefix="gs://b/training", name="t1",
                                   dry_run=False, endpoint_out=str(tmp_path / "out/endpoint"),
                                   log_dir=str(tmp_path / "runs"))
    assert tune.main(args) == 0
    assert (tmp_path / "out/endpoint").read_text() == "projects/1/endpoints/7"
    record = json.loads((tmp_path / "runs/t1/tuning_record.json").read_text(encoding="utf-8"))
    assert record["final_state"] == "JOB_STATE_SUCCEEDED" and record["curves"]["curves_status"] == "ok"
    log = (tmp_path / "runs/t1/train.log").read_text(encoding="utf-8")
    assert "train_total_loss" in log and ("WARNING could not finish the W&B run" in log) == wandb_fails
    if not wandb_fails:
        assert "curves.json" in {p.name for p in (tmp_path / "runs/t1").iterdir()}


def test_a_match_split_by_a_line_break_still_drops_a_tuning_example():
    from training.build_sft import example_flagged
    ex = {"contents": [{"role": "user", "parts": [{"text": "A tool for sexually\nexplicit images."}]},
                       {"role": "model", "parts": [{"text": "ok"}]}]}
    assert example_flagged(ex)
    assert not example_flagged({"contents": [{"role": "user", "parts": [{"text": "A graph database."}]}]})


def test_evaluation_env_selects_the_retriever(tmp_path):
    from types import SimpleNamespace

    from training.evaluate import evaluation_env

    def env(**kwargs):
        args = SimpleNamespace(answer_model="", answer_location="", retriever="corpus", retriever_url="", **{})
        vars(args).update(kwargs)
        return evaluation_env(args, tmp_path)

    assert env()["FOMO_RETRIEVER"] == "corpus" and "FOMO_RETRIEVER_URL" not in env()          # the default: keyword
    hybrid = env(retriever="hybrid", retriever_url="https://rag.example")
    assert (hybrid["FOMO_RETRIEVER"], hybrid["FOMO_RETRIEVER_URL"]) == ("hybrid", "https://rag.example")
    assert hybrid["FOMO_CORPUS_DIR"] == str(tmp_path)                 # the keyword side still reads the snapshot
    with pytest.raises(ValueError, match="--retriever-url"):
        env(retriever="hybrid")
    assert env(answer_model="m", answer_location="us")["LLM_ANSWER_MODEL"] == "m"
