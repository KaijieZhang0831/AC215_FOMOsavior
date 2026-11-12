"""Split rules, Vertex tuning file format and the tuning job config; offline, no GCP or W&B calls."""
import json
from pathlib import Path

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
        rows = [json.loads(l) for l in (tmp_path / name).read_text(encoding="utf-8").splitlines()]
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
    assert set(tasks) == {"build-data", "tune", "evaluate", "evaluate-2", "evaluate-3"}
    assert tasks["tune"]["dependentTasks"] == ["build-data"] and tasks["evaluate-3"]["dependentTasks"] == ["tune"]
    assert "dependentTasks" not in tasks["evaluate"] and "dependentTasks" not in tasks["evaluate-2"]  # run during tuning
    assert tasks["tune"]["cachingOptions"] == {}   # never cached: a cached tune would report an old job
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
    ev = [json.loads(l) for l in (tmp_path / "run1/events.jsonl").read_text(encoding="utf-8").splitlines()]
    assert ev[0]["event"] == "curve_point" and ev[0]["vertex/train_total_loss"] == 0.5
    assert log.sync() is None   # no bucket: stays local


def test_no_tuning_example_contains_text_the_content_filter_flags(tmp_path):
    from agent.content_filter import flagged
    s = json.loads((ROOT / "benchmark/splits/split_v1.json").read_text(encoding="utf-8"))
    manifest = build(ROOT, s, tmp_path)
    for f in tmp_path.glob("sft_*.jsonl"):
        assert not any(flagged(l) for l in f.read_text(encoding="utf-8").splitlines())
    assert not any("sensitive" in x["reason"] for x in manifest["left_out"])   # the prompt filter already caught all


def test_curves_are_read_from_a_metrics_file_in_the_layouts_vertex_may_use():
    from training.tune import curves_from_metrics
    rows = [{"step": 1, "train_total_loss": "1.5", "time": 9}, {"step": 2, "train_total_loss": 1.2}]
    assert curves_from_metrics(rows) == {"train_total_loss": [(1, 1.5), (2, 1.2)]}
    nested = {"metrics": {"eval_total_loss": [{"step": 5, "value": 0.8}], "train_total_loss": [[5, 1.0]]}}
    assert curves_from_metrics(nested) == {"eval_total_loss": [(5, 0.8)], "train_total_loss": [(5, 1.0)]}
    clash = {"train": [{"step": 1, "loss": 1.0}], "eval": [{"step": 1, "loss": 2.0}]}
    assert curves_from_metrics(clash) == {"train_loss": [(1, 1.0)], "eval_loss": [(1, 2.0)]}
    assert curves_from_metrics({"note": "x", "n": 3}) == {}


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
    texts = iter([None, json.dumps([{"step": 1, "train_total_loss": 2.0}]),
                  json.dumps([{"step": 1, "train_total_loss": 2.0}, {"step": 2, "train_total_loss": 1.0,
                                                                     "eval_total_loss": 1.5}])])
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
    steps = [d["vertex/step"] for d in run.logged]
    assert steps == [1, 2] and run.logged[1]["vertex/best_eval_total_loss"] == 1.5
    assert "vertex/train_total_perplexity" in run.logged[0]
    assert (tmp_path / "r/vertex_metrics.json").exists()
    assert tr.summary()["curves_status"] == "ok" and tr.summary()["best/eval_total_loss"] == 1.5


def test_the_tracker_says_loudly_when_a_job_has_no_curves(tmp_path, monkeypatch):
    from training import tune
    monkeypatch.setattr(tune, "read_metrics_text", lambda uri, project: '{"unknown": "layout"}')
    run, log = _Run(), RunLog(tmp_path / "r")
    tr = tune.CurveTracker(run, log, None, 2)
    assert tr.poll(_Job("gs://b/metrics.json")) == 0
    tr.save()
    text = (tmp_path / "r/train.log").read_text(encoding="utf-8")
    assert "WARNING curves" in text and "WARNING no loss curves" in text
    assert tr.summary()["curves_status"] == "none" and (tmp_path / "r/vertex_metrics.json").exists()
