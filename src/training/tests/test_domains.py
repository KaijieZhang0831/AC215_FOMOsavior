"""The Domains list for the page: areas.yaml for names and groups, a snapshot for repo counts. No network."""
import json
from pathlib import Path

import pytest

from training import domains

SCHEMA = Path(__file__).resolve().parents[3] / "src" / "corpus" / "corpus" / "metrics_schema.sql"
YAML = """areas:

  # ---------- databases ----------

  rust-database:
    description: Rust databases - storage engines written in Rust
    topics: [database]

  # ---------- packaging ----------
  python-packaging:
    description: Python packaging - installers and lock files
    topics: [packaging]
  empty-one:
    topics: [x]
"""


def test_groups_come_from_the_comment_headings():
    assert domains.groups(YAML) == {"rust-database": "databases", "python-packaging": "packaging",
                                    "empty-one": "packaging"}


def test_domains_with_counts_from_the_snapshot(tmp_path):
    from agent.fakes import build_fake_db
    db = build_fake_db(tmp_path / "fomo.duckdb", schema=SCHEMA)
    (tmp_path / "areas.yaml").write_text(YAML)
    data = domains.domains(tmp_path / "areas.yaml", db)
    assert data["as_of"] == "2026-10-14"
    first, second, third = data["domains"]
    assert first == {"id": "rust-database", "name": "Rust databases", "group": "databases", "repo_count": 4,
                     "description": "Rust databases - storage engines written in Rust",
                     "example": "Which projects in Rust databases gained the most stars in the past 30 days?"}
    assert second["repo_count"] == 3 and second["name"] == "Python packaging"
    assert third["name"] == "empty one" and third["repo_count"] is None


def test_main_writes_json_and_works_without_db(tmp_path, capsys):
    (tmp_path / "areas.yaml").write_text(YAML)
    out = tmp_path / "d.json"
    assert domains.main(["--areas", str(tmp_path / "areas.yaml"), "--out", str(out)]) == 0
    data = json.loads(out.read_text())
    assert len(data["domains"]) == 3 and data["as_of"] is None and "3 areas" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        domains.main(["--db", str(tmp_path / "none.duckdb"), "--out", str(out)])


def test_the_real_areas_file_parses():
    data = domains.domains()
    assert len(data["domains"]) >= 60 and all(d["group"] for d in data["domains"])
