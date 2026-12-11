"""The CLI subcommands (training/__main__.py) and the pipeline submit call; offline, no GCP or W&B calls."""
import json
import sys
import types
from pathlib import Path

import duckdb

import training.__main__ as cli
from training import build_sft, pipeline, tune
from training.evidence import result_sha

ROOT = Path(__file__).resolve().parents[3]


def test_split_command_writes_the_frozen_split(tmp_path, capsys):
    out = tmp_path / "splits/split_v1.json"
    assert cli.cmd_split(types.SimpleNamespace(out=str(out))) == 0
    written = json.loads(out.read_text(encoding="utf-8"))
    committed = json.loads((ROOT / "benchmark/splits/split_v1.json").read_text(encoding="utf-8"))
    assert written["assignments"] == committed["assignments"]
    assert f"wrote {out}" in capsys.readouterr().out


def test_evidence_command_writes_the_results_file_under_the_root(tmp_path, monkeypatch, capsys):
    snap = tmp_path / "snap"
    snap.mkdir()
    con = duckdb.connect(str(snap / "fomo.duckdb"))
    con.execute("CREATE TABLE t AS SELECT 'a/one' AS repo_name, 5 AS n")
    con.close()
    con = duckdb.connect(str(snap / "docs.duckdb"))
    con.execute("CREATE TABLE docs (doc_id VARCHAR, doc_type VARCHAR, repo_name VARCHAR, title VARCHAR, text VARCHAR)")
    con.close()
    bench = tmp_path / "questions_ms3.json"
    bench.write_text(json.dumps({"version": "v", "data_version": "dv", "snapshot_date": "2026-10-28", "questions": [
        {"id": "q1", "expected_behavior": "answer", "evidence_sql": ["SELECT repo_name, n FROM t"],
         "evidence_result_sha": [result_sha(["repo_name", "n"], [["a/one", 5]])]}]}), encoding="utf-8")
    monkeypatch.setattr(cli, "ROOT", tmp_path)   # the results file goes under the (fake) repo root
    assert cli.cmd_evidence(types.SimpleNamespace(bench=str(bench), snapshot=str(snap))) == 0
    data = json.loads((tmp_path / "benchmark/query_results/ms3_query_results.json").read_text(encoding="utf-8"))
    assert data["items"]["q1"]["queries"][0]["sha_ok"] and data["mismatched"] == []
    assert "1 items" in capsys.readouterr().out


def test_build_command_passes_the_split_and_paths_to_build(tmp_path, monkeypatch, capsys):
    split = tmp_path / "split.json"
    split.write_text(json.dumps({"version": "split_v1"}), encoding="utf-8")
    seen = {}

    def fake_build(root, s, out, trajectories):
        seen.update(root=root, split=s, out=out, trajectories=trajectories)
        return {"files": {"sft_train.jsonl": {"examples": 1}}, "examples_by_source": {}, "left_out_by_reason": {},
                "notes": []}

    monkeypatch.setattr(build_sft, "build", fake_build)
    args = types.SimpleNamespace(split=str(split), out=str(tmp_path / "out"), trajectories=str(tmp_path / "t.jsonl"))
    assert cli.cmd_build(args) == 0
    assert seen == {"root": cli.ROOT, "split": {"version": "split_v1"}, "out": tmp_path / "out",
                    "trajectories": tmp_path / "t.jsonl"}
    printed = json.loads(capsys.readouterr().out)
    assert set(printed) == {"files", "examples_by_source", "left_out_by_reason"}


def test_curves_and_tune_commands_return_what_the_tune_module_returns(monkeypatch):
    args = types.SimpleNamespace(job="9")
    monkeypatch.setattr(tune, "backfill", lambda a: 3 if a is args else -1)
    monkeypatch.setattr(tune, "main", lambda a: 4 if a is args else -1)
    assert cli.cmd_curves(args) == 3
    assert cli.cmd_tune(args) == 4


def test_pipeline_command_compiles_and_submits(tmp_path, monkeypatch, capsys):
    seen = {}
    monkeypatch.setattr(pipeline, "submit", lambda spec, params, cache: seen.update(
        spec=spec, params=params, cache=cache) or "https://console/run/1")
    args = types.SimpleNamespace(image=None, out=str(tmp_path / "p.yaml"), action="run", base_model="gemini-3.5-flash",
                                 epochs=2, lr_multiplier=0.5, adapter_size=8, no_cache=True)
    assert cli.cmd_pipeline(args) == 0
    assert seen["spec"] == tmp_path / "p.yaml" and seen["spec"].exists() and seen["cache"] is False
    assert seen["params"] == {"base_model": "gemini-3.5-flash", "epochs": 2, "lr_multiplier": 0.5, "adapter_size": 8}
    out = capsys.readouterr().out
    assert f"(image {pipeline.IMAGE})" in out and "submitted: https://console/run/1" in out


def test_submit_starts_a_vertex_pipeline_job(tmp_path, monkeypatch):
    import google.cloud
    calls = {}

    class FakeJob:
        def __init__(self, **kw):
            calls["job"] = kw

        def submit(self, service_account):
            calls["service_account"] = service_account

        def _dashboard_uri(self):
            return "https://console/pipelines/1"

    fake = types.ModuleType("google.cloud.aiplatform")
    fake.init = lambda **kw: calls.update(init=kw)
    fake.PipelineJob = FakeJob
    monkeypatch.setitem(sys.modules, "google.cloud.aiplatform", fake)
    monkeypatch.setattr(google.cloud, "aiplatform", fake, raising=False)
    spec = tmp_path / "p.yaml"
    assert pipeline.submit(spec, {"epochs": 3}, cache=False, service_account="sa@p") == "https://console/pipelines/1"
    assert calls["init"] == {"project": pipeline.PROJECT, "location": pipeline.REGION,
                             "staging_bucket": pipeline.PIPELINE_ROOT}
    assert calls["job"] == {"display_name": pipeline.NAME, "template_path": str(spec),
                            "pipeline_root": pipeline.PIPELINE_ROOT, "parameter_values": {"epochs": 3},
                            "enable_caching": False}
    assert calls["service_account"] == "sa@p"
