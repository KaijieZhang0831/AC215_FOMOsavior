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


def test_the_file_says_which_data_it_was_written_from(tmp_path):
    import duckdb
    from agent.fakes import build_fake_db
    db = build_fake_db(tmp_path / "fomo.duckdb", schema=SCHEMA)
    (tmp_path / "areas.yaml").write_text(YAML)
    data = domains.domains(tmp_path / "areas.yaml", db)
    assert data["data_version"] is None and data["docs"] is None          # a synthetic snapshot names no release
    assert data["repos"] >= max(d["repo_count"] or 0 for d in data["domains"])   # all repos, each counted once
    with duckdb.connect(str(db)) as con:
        con.execute("INSERT INTO export_meta VALUES (TIMESTAMP '2026-12-01', 'older', ''), "
                    "(TIMESTAMP '2026-12-14', 'v3-x', '')")
    manifest = tmp_path / "docs.manifest.json"
    manifest.write_text(json.dumps({"data_version": "fa11", "generated_at": "2026-10-28 04:36:46", "n_docs": 80863}))
    out = tmp_path / "d.json"
    assert domains.main(["--areas", str(tmp_path / "areas.yaml"), "--db", str(db), "--docs-manifest", str(manifest),
                         "--out", str(out)]) == 0
    data = json.loads(out.read_text())
    assert data["data_version"] == "v3-x"                                  # the newest export_meta row
    assert data["docs"] == {"data_version": "fa11", "generated_at": "2026-10-28", "n_docs": 80863}
    with pytest.raises(SystemExit):
        domains.main(["--docs-manifest", str(tmp_path / "none.json"), "--out", str(out)])


def test_the_committed_page_and_domains_list_come_from_one_data_release():
    """public/trends.html and src/domains.json are written by two commands and the site shows them side by side,
    so both must come from the same snapshot, and a page over a made-up log must say that it is one."""
    frontend = Path(__file__).resolve().parents[3] / "src" / "frontend"
    page_file, domains_file = frontend / "public" / "trends.html", frontend / "src" / "domains.json"
    if not page_file.is_file() or not domains_file.is_file():
        pytest.skip("src/frontend is not available next to src/training")
    page = page_file.read_text(encoding="utf-8")
    board = json.loads(page.split("const D = ", 1)[1].split(";\n", 1)[0])
    listed = json.loads(domains_file.read_text(encoding="utf-8"))
    assert board["leaders"]["data_version"] and board["leaders"]["data_version"] == listed["data_version"]
    assert board["leaders"]["as_of"] == listed["as_of"]
    assert [d["id"] for d in listed["domains"]] == [d["id"] for d in domains.domains()["domains"]]   # config/areas.yaml
    assert set(board["leaders"]["areas"]) <= {d["id"] for d in listed["domains"]}
    if board["sample"]:
        assert "Simulated questions and cited posts are for demonstration, not real visitor activity." in page
