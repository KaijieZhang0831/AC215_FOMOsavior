"""Split rules, Vertex tuning file format and the tuning job config; offline, no GCP or W&B calls."""
import json
from pathlib import Path

from training import split as sp
from training.build_sft import answer_prompt, build, check, missing_facts, norm
from training.tune import console_url, job_config, metric_rows, new_metric_points

ROOT = Path(__file__).resolve().parents[3]
RECORD = ROOT / "benchmark/record"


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
    assert manifest["examples_by_source"].keys() == {"kaijie_cc/train", "kaijie_cc/validation"}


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


def test_job_config_and_metric_parsing():
    cfg = job_config("run", 3, 1.0, 4, "gs://b/v.jsonl")
    assert cfg.epoch_count == 3 and cfg.adapter_size.value == "ADAPTER_SIZE_FOUR"
    assert cfg.validation_dataset.gcs_uri == "gs://b/v.jsonl"
    assert metric_rows('{"step": 1, "loss": "0.5", "note": "x"}\n{"step": 2, "loss": 0.4}') == \
        [{"step": 1.0, "loss": 0.5}, {"step": 2.0, "loss": 0.4}]
    assert metric_rows("step,loss\n1,0.9\n") == [{"step": 1.0, "loss": 0.9}]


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


def test_metric_rows_are_logged_once_on_their_own_axis():
    seen = set()
    first = {"metrics.jsonl": '{"step": 10, "loss": 0.9}\n{"step": 20, "loss": 0.7}'}
    assert new_metric_points(first, seen) == [{"vertex/step": 10, "vertex/loss": 0.9},
                                              {"vertex/step": 20, "vertex/loss": 0.7}]
    # the next poll sees the same file grown by one row: only the new row is logged
    grown = {"metrics.jsonl": first["metrics.jsonl"] + '\n{"step": 30, "loss": 0.5}'}
    assert new_metric_points(grown, seen) == [{"vertex/step": 30, "vertex/loss": 0.5}]
    assert new_metric_points(grown, seen) == []


def test_console_url_points_at_the_tuning_job():
    url = console_url("projects/123/locations/us-central1/tuningJobs/456", "ac215-508704")
    assert url.endswith("/locations/us-central1/tuning/tuningJob/456?project=ac215-508704")


def test_pipeline_passes_the_image_to_every_step(tmp_path):
    import yaml
    from training.pipeline import compile_pipeline
    spec = yaml.safe_load(compile_pipeline(tmp_path / "p.yaml", image="reg/training:abc123").read_text())
    envs = [e for ex in spec["deploymentSpec"]["executors"].values() for e in ex["container"].get("env", [])]
    assert {"name": "TRAINING_IMAGE", "value": "reg/training:abc123"} in envs
