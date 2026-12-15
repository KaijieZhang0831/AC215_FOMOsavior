"""Retraining trigger and deployment decision (training/retrain.py): offline, the tuning build is a stand-in."""
import json

import pytest

from training import build_sft, retrain

LAST = {"run": "r1", "date": "2026-11-12", "code_version": "abc1234", "split_version": "split_v1",
        "data_version": "v1", "files": {"sft_train.jsonl": {"sha256": "a" * 64, "examples": 10},
                                        "sft_validation.jsonl": {"sha256": "b" * 64, "examples": 2}}}


def fake_build(train_sha="a" * 64, data_version="v1", train_n=10):
    def build(root, split, out_dir, trajectories=None):
        return {"split_version": "split_v1", "evidence": {"data_version": data_version},
                "files": {"sft_train.jsonl": {"sha256": train_sha, "examples": train_n},
                          "sft_validation.jsonl": {"sha256": "b" * 64, "examples": 2}}}
    return build


@pytest.fixture
def record(tmp_path):
    path = tmp_path / "last_tuning.json"
    path.write_text(json.dumps(LAST))
    (tmp_path / "benchmark/splits").mkdir(parents=True)
    (tmp_path / "benchmark/splits/split_v1.json").write_text(json.dumps({"version": "split_v1"}))
    return path


def test_unchanged_tuning_files_mean_no_retraining(record, monkeypatch, capsys):
    monkeypatch.setattr(build_sft, "build", fake_build())
    assert retrain.check(record, root=record.parent) == 0
    assert "up to date" in capsys.readouterr().out


def test_a_changed_file_makes_retraining_due_and_prints_the_plan(record, monkeypatch, capsys):
    monkeypatch.setattr(build_sft, "build", fake_build(train_sha="c" * 64, train_n=12))
    assert retrain.check(record, root=record.parent) == retrain.DUE
    out = capsys.readouterr().out
    assert "sft_train.jsonl: content changed (10 -> 12 examples, sha256 aaaaaaaa -> cccccccc)" in out
    assert "not started by this command" in out and "scripts/run_pipeline.sh run" in out


def test_a_new_data_version_is_a_trigger_too(record, monkeypatch, capsys):
    monkeypatch.setattr(build_sft, "build", fake_build(data_version="v2"))
    assert retrain.check(record, root=record.parent, as_json=True) == retrain.DUE
    report = json.loads(capsys.readouterr().out)
    assert report["retrain_due"] and report["reasons"] == ["data version of the evidence: v1 -> v2"]
    assert report["plan"] == retrain.PLAN


def test_no_record_means_nothing_to_compare(tmp_path, capsys):
    assert retrain.check(tmp_path / "missing.json", root=tmp_path) == 2


def test_changes_lists_new_and_dropped_files():
    now = {"split_version": "split_v1", "data_version": "v1",
           "files": {"sft_train.jsonl": LAST["files"]["sft_train.jsonl"], "fc_train.jsonl": {"sha256": "d", "examples": 3}}}
    assert retrain.changes(LAST, now) == ["fc_train.jsonl: new (3 examples)", "sft_validation.jsonl: no longer built"]
    assert retrain.changes(LAST, {**now, "files": LAST["files"]}) == []


def item(i, coverage):
    return {"id": f"q{i}", "expected": "answer", "got": "answer", "result": "correct", "error": None,
            "judge": {"coverage": coverage, "red_flags_hit": 0}}


def reports(tmp_path, champ_cov, chall_cov, n=40):
    a, b = tmp_path / "deployed.json", tmp_path / "tuned.json"
    a.write_text(json.dumps({"items": [item(i, champ_cov) for i in range(n)]}))
    b.write_text(json.dumps({"items": [item(i, chall_cov) for i in range(n)]}))
    return str(a), str(b)


def test_decide_promotes_a_better_model_in_two_runs(tmp_path):
    a, b = reports(tmp_path, 0.3, 0.6)
    out = tmp_path / "decision.json"
    assert retrain.decide([a, a], [b, b], endpoint="projects/p/locations/us/endpoints/1", out=str(out)) == 0
    decision = json.loads(out.read_text())
    assert decision["promote"] and decision["answer_model"] == "projects/p/locations/us/endpoints/1"
    assert "LLM_ANSWER_MODEL" in decision["action"]


def test_decide_keeps_the_deployed_model_otherwise(tmp_path):
    a, b = reports(tmp_path, 0.6, 0.3)
    out = tmp_path / "decision.json"
    assert retrain.main(["decide", "--champion", a, "--challenger", b, "--champion", a, "--challenger", b,
                         "--endpoint", "e", "--out", str(out)]) == 1
    decision = json.loads(out.read_text())
    assert not decision["promote"] and decision["answer_model"] is None
    assert decision["action"].startswith("keep the deployed answer model")


def test_the_pipelines_gate_step_exits_zero_and_keeps_the_decision_in_its_file(tmp_path):
    a, b = reports(tmp_path, 0.6, 0.3)
    out = tmp_path / "decision.json"
    assert retrain.main(["decide", "--champion", a, "--challenger", b, "--name", "this run", "--endpoint", "e",
                         "--out", str(out), "--exit-zero"]) == 0             # keep is a result, not a failed step
    decision = json.loads(out.read_text())
    assert not decision["promote"] and decision["runs"][0]["name"] == "this run"
    assert decision["criteria"]["5 replicated (at least 2 runs)"] is False      # one run never promotes


def test_decide_needs_one_challenger_per_champion(tmp_path):
    a, b = reports(tmp_path, 0.3, 0.6)
    with pytest.raises(ValueError):
        retrain.decide([a, a], [b])
