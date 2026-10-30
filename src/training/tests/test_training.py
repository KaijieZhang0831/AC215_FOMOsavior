"""Split rules, Vertex tuning file format and the tuning job config; offline, no GCP or W&B calls."""
import json
from pathlib import Path

from training import split as sp
from training.build_sft import build, check, data_section, norm
from training.tune import job_config, metric_rows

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
            assert set(ex) == {"systemInstruction", "contents"}
            question = ex["contents"][0]["parts"][0]["text"].split("\n\nData:")[0]
            assert norm(question) not in test_texts


def test_data_section_uses_the_items_facts_and_window():
    q = {"key_facts": [{"fact": "X gained 120 stars", "value": 120, "sql_index": 0},
                       {"fact": "README says 'fast'", "value": "fast", "sql_index": 1}],
         "evidence_sql": ["SELECT 1 FROM repo_trends", "SELECT text FROM d.docs"],
         "window": {"start": "2026-09-28", "end": "2026-10-28", "rule": "last 30 days"},
         "definitions": {"hot": "stars_30d"}}
    text = data_section(q, "2026-10-28")
    assert text.startswith("Data:\nas_of: 2026-10-28; window: 2026-09-28 to 2026-10-28 (last 30 days)")
    assert "- X gained 120 stars" in text and "Facts from the documents" in text and "hot = stars_30d" in text
    assert data_section({"key_facts": []}, "2026-10-28") == ""


def test_job_config_and_metric_parsing():
    cfg = job_config("run", 3, 1.0, 4, "gs://b/v.jsonl")
    assert cfg.epoch_count == 3 and cfg.adapter_size.value == "ADAPTER_SIZE_FOUR"
    assert cfg.validation_dataset.gcs_uri == "gs://b/v.jsonl"
    assert metric_rows('{"step": 1, "loss": "0.5", "note": "x"}\n{"step": 2, "loss": 0.4}') == \
        [{"step": 1.0, "loss": 0.5}, {"step": 2.0, "loss": 0.4}]
    assert metric_rows("step,loss\n1,0.9\n") == [{"step": 1.0, "loss": 0.9}]
