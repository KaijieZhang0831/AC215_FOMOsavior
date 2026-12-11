"""Offline tests for the corpus CLI (corpus/__main__.py) and the small helpers it uses: every command runs against a
temp DuckDB, the fake GitHub / HN session from test_corpus.py and a one-area config. No network, no token, no DVC."""
import argparse
import json

import pytest
import yaml

from corpus import __main__ as cli
from corpus import db, rank as rk
from corpus import selftest as st_mod
from corpus.client import Client
from corpus.config import Area, load_areas
from corpus.stages import version_or_none
from corpus.versioning import dvc_hint
from test_corpus import FakeSession

AREAS = [Area("python-packaging", "Python packaging tools", ["packaging", "package-manager"], seeds=["astral-sh/uv"])]


@pytest.fixture
def env(tmp_path, monkeypatch):
    """Point the CLI at tmp_path/data/corpus.duckdb, a fixed area list and the fake session."""
    db_path = tmp_path / "data" / "corpus.duckdb"
    real_connect = db.connect
    monkeypatch.setattr(db, "DB_PATH", db_path)
    monkeypatch.setattr(db, "connect", lambda path=db_path: real_connect(path))
    monkeypatch.setattr(cli, "load_areas", lambda: AREAS)
    fake = FakeSession()
    monkeypatch.setattr(cli, "Client", lambda con, budget=400, keep_raw=True: Client(con, token="t", session=fake, budget=budget, keep_raw=keep_raw))
    monkeypatch.setattr(rk, "SEARCH_PAUSE", 0)
    for var in ("CORPUS_DVC", "CORPUS_RANK_BUDGET", "CORPUS_RUN_BUDGET", "CORPUS_DVC_GIT_PUSH"):
        monkeypatch.delenv(var, raising=False)
    return db_path.parent


def ns(**kw):
    """The Namespace `corpus daemon` builds (it carries both the select and the ingest options)."""
    base = dict(top=20, pool=40, areas=None, all=False, source=None, budget=None, no_raw=False,
                interval_hours=24.0, max_runs=1, force_rank=False)
    return argparse.Namespace(**{**base, **kw})


def query(sql, *params):
    con = db.connect()
    try:
        return con.execute(sql, list(params)).fetchall()
    finally:
        con.close()


def runs():
    return [r[0] for r in query("SELECT kind FROM ingest_run ORDER BY rowid")]


def select_and_ingest():
    assert cli.main(["select"]) == 0
    assert cli.main(["ingest"]) == 0


# ---------- helpers ----------

def test_load_areas_reads_yaml(tmp_path):
    f = tmp_path / "areas.yaml"
    f.write_text("areas:\n"
                 "  python-packaging:\n    description: pkg\n    topics: [packaging]\n    seeds: [astral-sh/uv]\n    keywords: [lockfile]\n"
                 "  bare:\n    description:\n", encoding="utf-8")
    areas = load_areas(f)
    assert [a.name for a in areas] == ["python-packaging", "bare"]
    assert areas[0] == Area("python-packaging", "pkg", ["packaging"], ["astral-sh/uv"], ["lockfile"])
    assert areas[1] == Area("bare", "", [], [], [])


def test_dvc_hint_names_the_version():
    hint = dvc_hint("abc123")
    assert "corpus_abc123" in hint and 'corpus data abc123' in hint and "dvc push" in hint and "dvc add data/docs" in hint


def test_budget_prefers_flag_then_env_then_default(monkeypatch):
    monkeypatch.delenv("CORPUS_X_BUDGET", raising=False)
    assert cli._budget(argparse.Namespace(budget=7), "CORPUS_X_BUDGET", 100) == 7
    assert cli._budget(argparse.Namespace(), "CORPUS_X_BUDGET", 100) == 100
    monkeypatch.setenv("CORPUS_X_BUDGET", "55")
    assert cli._budget(argparse.Namespace(budget=None), "CORPUS_X_BUDGET", 100) == 55


def test_version_or_none_and_last_select_age(env):
    con = db.connect()
    assert version_or_none(con) is None and cli._last_select_age_h(con) is None
    con.close()
    select_and_ingest()
    assert cli.main(["process"]) in (0, 1)
    con = db.connect()
    assert version_or_none(con) == query("SELECT version FROM data_version")[0][0]
    assert 0 <= cli._last_select_age_h(con) < 1
    con.close()


def test_log_run_writes_an_ingest_run_row(env):
    con = db.connect()
    cli._log_run(con, "r1", "ingest", cli.utcnow(), 3, None, {"new": 1, "changed": 2, "unchanged": 4}, "boom", "v1")
    row = con.execute("SELECT kind, repos_visited, api_calls, n_docs_new, n_docs_changed, n_docs_unchanged, error, data_version "
                      "FROM ingest_run WHERE run_id = 'r1'").fetchone()
    con.close()
    assert row == ("ingest", 3, 0, 1, 2, 4, "boom", "v1")


def test_publish_writes_files_and_survives_failures(env, monkeypatch):
    con = db.connect()
    cli._publish(con)
    assert {"hot.json", "dashboard.json", "docs.manifest.json", "fomo.duckdb"} <= {p.name for p in env.iterdir()}
    (env / "fomo.duckdb").unlink()
    cli._export_metrics(con)
    assert (env / "fomo.duckdb").exists()

    def boom(*_a, **_k):
        raise RuntimeError("disk full")
    monkeypatch.setattr(cli, "publish", boom)
    monkeypatch.setattr(cli.metrics_db, "build", boom)
    cli._publish(con)                                   # both failures are logged, never raised
    con.close()


# ---------- stages ----------

def test_select_tracks_seed_and_logs_run(env):
    assert cli.main(["select", "--top", "5", "--pool", "10", "--areas", "python-packaging"]) == 0
    assert query("SELECT area, repo_name, status FROM area_member") == [("python-packaging", "astral-sh/uv", "seed")]
    assert runs() == ["select"]
    assert (env / "hot.json").exists()


def test_select_stops_cleanly_when_budget_is_exhausted(env):
    assert cli.main(["select", "--budget", "1"]) == 0
    assert query("SELECT error FROM ingest_run")[0][0].startswith("cycle budget of 1")


def test_ingest_needs_tracked_projects(env):
    assert cli.main(["ingest"]) == 1
    assert runs() == []


def test_ingest_fetches_docs_and_republishes_during_progress(env, monkeypatch):
    assert cli.main(["select"]) == 0
    published = []
    real_publish = cli.publish
    monkeypatch.setattr(cli, "publish", lambda con, out: published.append(out) or real_publish(con, out))
    monkeypatch.setattr(cli, "PUBLISH_EVERY_S", -1)    # every progress callback republishes
    assert cli.main(["ingest", "--source", "readme,release,hn", "--budget", "50", "--no-raw"]) == 0
    assert len(published) == 3                         # before, once during the run (1 repo), after
    assert {r[0] for r in query("SELECT doc_type FROM doc")} == {"readme", "release_note", "hn_story"}
    assert query("SELECT kind, repos_visited, n_docs_new FROM ingest_run WHERE kind = 'ingest'") == [("ingest", 1, 3)]
    assert query("SELECT count(*) FROM raw_fetch")[0][0] == 0


def test_ingest_budget_exhausted_is_logged(env):
    assert cli.main(["select"]) == 0
    assert cli.main(["run", "--budget", "1"]) == 0
    assert query("SELECT error FROM ingest_run WHERE kind = 'ingest'")[0][0].startswith("cycle budget of 1")


def test_process_stamps_a_version(env):
    select_and_ingest()
    rc = cli.main(["process"])
    version = query("SELECT version FROM data_version")[0][0]
    assert query("SELECT data_version, n_docs_unchanged FROM ingest_run WHERE kind = 'process'") == [(version, 3)]
    assert (env / "versions" / f"{version}.json").exists()
    failed = query("SELECT count(*) FROM metric WHERE ok = false AND severity = 'error'")[0][0]
    assert rc == (1 if failed else 0)


def test_publish_command_writes_reader_files(env):
    select_and_ingest()
    for f in ("hot.json", "docs.jsonl", "fomo.duckdb"):
        (env / f).unlink()
    assert cli.main(["publish"]) == 0
    assert {"hot.json", "docs.jsonl", "fomo.duckdb"} <= {p.name for p in env.iterdir()}
    assert sum(1 for _ in open(env / "docs.jsonl", encoding="utf-8")) == 3
    assert runs()[-1] == "publish"


# ---------- loop ----------

def test_cycle_runs_every_stage_then_skips_reselect(env, monkeypatch):
    pins = []
    monkeypatch.setenv("CORPUS_DVC", "1")
    monkeypatch.setenv("CORPUS_REPO", str(env.parent))
    monkeypatch.setattr(cli, "pin_with_dvc", lambda root, v, git_push=False: pins.append((root, v, git_push)) or {"status": "ok", "detail": "x"})
    assert cli.cycle(ns()) is True
    assert runs() == ["select", "ingest", "process"]
    assert {r[0] for r in query("SELECT phase FROM health_check")} == {"preflight", "postcheck"}
    version = query("SELECT version FROM data_version")[0][0]
    assert pins == [(str(env.parent), version, False)]
    # second cycle the same day: select is skipped (RANK_MIN_GAP_H)
    cli.cycle(ns())
    assert runs().count("select") == 1 and runs().count("ingest") == 2


def test_cycle_stops_when_preflight_fails(env, monkeypatch):
    monkeypatch.setattr(cli, "load_areas", lambda: [Area("bad", "", [], seeds=["not-a-repo"])])
    assert cli.cycle(ns()) is False
    assert runs() == []


def test_pin_helper_only_runs_when_enabled(env, monkeypatch):
    calls = []
    monkeypatch.setattr(cli, "pin_with_dvc", lambda *a, **k: calls.append(a) or {"status": "failed", "detail": "no remote"})
    con = db.connect()
    cli._pin(con)                                      # CORPUS_DVC unset
    monkeypatch.setenv("CORPUS_DVC", "1")
    cli._pin(con)                                      # no data version yet
    assert calls == []
    con.execute("INSERT INTO data_version VALUES ('v1', now(), 0, 0, '{}')")
    cli._pin(con)
    con.close()
    assert calls == [(str(env.parent), "v1")]


def test_pin_command(env, monkeypatch, capsys):
    calls = []
    result = {"status": "ok", "detail": "corpus_v1: dvc add"}
    monkeypatch.setattr(cli, "pin_with_dvc", lambda repo, v, push_data, git_push: calls.append((repo, v, push_data, git_push)) or result)
    assert cli.main(["pin", "--repo", "R"]) == 1
    assert "no data version yet" in capsys.readouterr().out and calls == []
    con = db.connect()
    con.execute("INSERT INTO data_version VALUES ('v1', now(), 0, 0, '{}')")
    con.close()
    assert cli.main(["pin", "--repo", "R", "--no-push", "--git-push"]) == 0
    assert calls == [("R", "v1", False, True)] and "ok: corpus_v1: dvc add" in capsys.readouterr().out
    result["status"] = "failed"
    assert cli.main(["pin", "--repo", "R"]) == 1


# ---------- inspection ----------

def test_check_command_phases(env):
    select_and_ingest()
    assert cli.main(["check", "--preflight"]) == 0
    assert {r[0] for r in query("SELECT phase FROM health_check")} == {"preflight"}
    assert cli.main(["check", "--post"]) == 0
    assert cli.main(["check"]) == 0
    assert query("SELECT phase, count(DISTINCT run_id) FROM health_check GROUP BY 1 ORDER BY 1") == [("postcheck", 2), ("preflight", 2)]


def test_check_command_fails_on_bad_config(env, monkeypatch):
    monkeypatch.setattr(cli, "load_areas", lambda: [])
    assert cli.main(["check", "--preflight"]) == 1


def test_selftest_command(tmp_path, env, monkeypatch):
    fake = FakeSession()
    monkeypatch.setattr(st_mod, "Client", lambda con, session=None, budget=60, keep_raw=True: Client(con, token="", session=fake, budget=budget))
    real_mkdtemp = st_mod.tempfile.mkdtemp
    monkeypatch.setattr(st_mod.tempfile, "mkdtemp", lambda prefix="": real_mkdtemp(prefix=prefix, dir=tmp_path))
    assert cli.main(["selftest", "--repo", "astral-sh/uv"]) == 0
    assert cli.main(["selftest", "--repo", "gone/repo", "--keep"]) == 1


def test_metrics_command(env, capsys):
    assert cli.main(["metrics"]) == 0
    assert "no metrics yet" in capsys.readouterr().out
    select_and_ingest()
    cli.main(["process"])
    capsys.readouterr()
    assert cli.main(["metrics"]) == 0
    out = capsys.readouterr().out
    assert "coverage.readme_share" in out and "quality.contract_invalid" in out
    n = query("SELECT count(*) FROM metric")[0][0]
    assert len(out.strip().splitlines()) == n


def test_snapshot_command(env, capsys):
    select_and_ingest()
    assert cli.main(["snapshot"]) == 0
    out = capsys.readouterr().out
    assert "(3 docs, 1 projects)" in out and "not yet recorded: last recorded None" in out and "dvc push" in out
    cli.main(["process"])
    capsys.readouterr()
    cli.main(["snapshot"])
    out = capsys.readouterr().out
    version = query("SELECT version FROM data_version")[0][0]
    assert f"data version {version}" in out and "not yet recorded" not in out and f"corpus_{version}" in out


def test_status_command(env, capsys):
    select_and_ingest()
    capsys.readouterr()
    assert cli.main(["status", "--top", "5"]) == 0
    out = capsys.readouterr().out
    assert "python-packaging" in out and "seed  astral-sh/uv" in out
    assert "1 hot/seed + 0 retained projects tracked" in out
    assert "last ingest" in out and "last select" in out
    assert "readme" in out and "release_note" in out and "hn_story" in out


def test_export_command(env, tmp_path):
    select_and_ingest()
    out = tmp_path / "docs.jsonl"
    assert cli.main(["export", "--out", str(out)]) == 0
    rows = [json.loads(line) for line in open(out, encoding="utf-8")]
    assert len(rows) == 3 and all(isinstance(r["meta"], dict) for r in rows)
    assert cli.main(["export", "--out", str(out), "--type", "readme,hn_story", "--since", "2000-01-01"]) == 0
    assert sorted(json.loads(line)["doc_type"] for line in open(out, encoding="utf-8")) == ["hn_story", "readme"]
    assert cli.main(["export", "--out", str(out), "--since", "2999-01-01"]) == 0
    assert out.read_text(encoding="utf-8") == ""


def test_export_metrics_command(env, tmp_path, capsys):
    select_and_ingest()
    out = tmp_path / "m" / "fomo.duckdb"
    out.parent.mkdir()
    capsys.readouterr()
    assert cli.main(["export-metrics", "--out", str(out)]) == 0
    assert out.exists() and capsys.readouterr().out.startswith(f"wrote {out}: repos=1")


def test_export_areas_command(env, tmp_path):
    assert cli.main(["select"]) == 0
    out = tmp_path / "domains_auto.yaml"
    assert cli.main(["export-areas", "--out", str(out)]) == 0
    text = out.read_text(encoding="utf-8")
    assert text.startswith("# generated by `corpus export-areas`")
    assert yaml.safe_load(text) == {"domains": {"python-packaging": {"description": "Python packaging tools",
                                                                    "repos": ["astral-sh/uv"], "packages": {}}}}
