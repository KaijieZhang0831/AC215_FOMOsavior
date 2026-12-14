"""The fixed queries (agent/fastpath.py) on the real data release, when a copy is here: set FOMO_V3_DB to its
fomo.duckdb (opened read-only, never changed). Skipped otherwise; CI has no copy of the release.

The expected numbers are never typed in: each check compares the fixed query with the website's own file
(src/frontend/src/domains.json, written from the same release by training/domains.py) or with an independent
query over the raw tables."""
import json
import os
from pathlib import Path

import pytest

from agent import fastpath, sqlguard

DB = os.environ.get("FOMO_V3_DB", "")
pytestmark = pytest.mark.skipif(not DB or not Path(DB).exists(), reason="FOMO_V3_DB (the release's fomo.duckdb) not set")
ROOT = Path(__file__).resolve().parents[3]
PAGE = json.loads((ROOT / "src" / "frontend" / "src" / "domains.json").read_text(encoding="utf-8"))
CHIP_AGENTS = "Which AI agent frameworks gained the most stars in the past 30 days?"
CHIP_PYTHON = "Which Python projects have gained the most stars in the past 30 days?"
COUNT_AGENTS = "How many repositories are tracked in the AI agents and agent frameworks area?"
CURRENT = "SELECT max(stars_30d) FROM repo_trend WHERE repo_id = (SELECT repo_id FROM repo_meta WHERE repo_name = ?) " \
          "AND status IN ('hot', 'seed')"


@pytest.fixture(scope="module")
def vcon():
    c = sqlguard.connect_readonly(DB)
    yield c
    c.close()


def result(question, con):
    r = fastpath.match(question, con)
    assert r is not None, question
    res = sqlguard.run(con, r.sql)
    return r, [dict(zip(res.columns, row)) for row in res.rows]


def test_the_website_list_was_written_from_this_release(vcon):
    version = vcon.execute("SELECT corpus_data_version FROM export_meta ORDER BY exported_at DESC LIMIT 1").fetchone()[0]
    assert version == PAGE["data_version"]


def test_every_area_count_is_the_browse_areas_count(vcon):
    assert len(PAGE["domains"]) == 63
    found = {}
    for d in PAGE["domains"]:
        r, (row,) = result(f"How many repositories are tracked in the {d['name']} area?", vcon)
        assert r.target == d["id"]
        found[d["id"]] = row["repos_tracked"]
        assert row["repos_tracked"] == row["in_latest_ranking"] + row["retained_from_past_year"]
    assert found == {d["id"]: d["repo_count"] for d in PAGE["domains"]}


def test_the_agents_area_count_is_computed_and_not_cut_by_repos_domain(vcon):
    r, (row,) = result(COUNT_AGENTS, vcon)
    raw = vcon.execute("SELECT count(DISTINCT repo_id) FROM repo_trend WHERE area = 'llm-agents'").fetchone()[0]
    page = next(d["repo_count"] for d in PAGE["domains"] if d["id"] == "llm-agents")
    first_area = vcon.execute("SELECT count(*) FROM repos WHERE domain = 'llm-agents'").fetchone()[0]
    planner = vcon.execute("SELECT count(*) FROM repos WHERE domain IN ('llm-agents', 'llm-app-frameworks')").fetchone()[0]
    assert r.target == "llm-agents" and row["repos_tracked"] == raw == page
    assert first_area < row["repos_tracked"] < planner   # what repos.domain gives, and what the planner answered


def test_repos_domain_differs_from_the_website_for_most_areas(vcon):
    differ = [d["id"] for d in PAGE["domains"] if vcon.execute(
        "SELECT count(*) FROM repos WHERE domain = ?", [d["id"]]).fetchone()[0] != d["repo_count"]]
    assert len(differ) > len(PAGE["domains"]) // 2


def reference_area(con, area):
    return con.execute("""
        SELECT m.repo_name, t.stars_30d FROM repo_trend t JOIN repo_meta m USING (repo_id)
        WHERE t.area = ? AND t.status <> 'retained'
        QUALIFY row_number() OVER (PARTITION BY m.repo_name ORDER BY t.stars_30d DESC NULLS LAST) = 1
        ORDER BY t.stars_30d DESC NULLS LAST, m.repo_name LIMIT 10""", [area]).fetchall()


def test_the_rising_chips_match_independent_queries(vcon):
    r, rows = result(CHIP_AGENTS, vcon)
    assert r.kind == "area_ranking" and r.target == "llm-agents"
    assert [(x["repo_name"], x["stars_30d"]) for x in rows] == [tuple(t) for t in reference_area(vcon, "llm-agents")]
    r, rows = result(CHIP_PYTHON, vcon)
    reference = vcon.execute("""
        SELECT m.repo_name, t.stars_30d FROM repo_trend t JOIN repo_meta m USING (repo_id)
        WHERE t.language = 'Python' AND t.status <> 'retained'
        QUALIFY row_number() OVER (PARTITION BY m.repo_name ORDER BY t.stars_30d DESC NULLS LAST) = 1
        ORDER BY t.stars_30d DESC NULLS LAST, m.repo_name LIMIT 10""").fetchall()
    assert r.kind == "language_ranking" and r.target == "Python"
    assert [(x["repo_name"], x["stars_30d"]) for x in rows] == [tuple(t) for t in reference]


def test_every_area_ranking_is_current_sorted_deduped_and_limited(vcon):
    stale = vcon.execute("""SELECT count(*) FROM (
        SELECT repo_name, max(stars_30d) FILTER (WHERE status IN ('hot', 'seed')) AS cur,
               max(stars_30d) FILTER (WHERE status = 'retained') AS stale
        FROM repo_trends GROUP BY 1) WHERE cur IS NOT NULL AND stale > cur""").fetchone()[0]
    assert stale > 0          # this release has repos whose retained row keeps a larger, older count
    for d in PAGE["domains"]:
        r, rows = result(d["example"], vcon)         # the question the Browse areas list fills in
        assert (r.kind, r.target) == ("area_ranking", d["id"])
        assert [(x["repo_name"], x["stars_30d"]) for x in rows] == [tuple(t) for t in reference_area(vcon, d["id"])]
        names = [x["repo_name"] for x in rows]
        assert len(names) == len(set(names)) <= fastpath.TOP
        for x in rows:
            assert x["stars_30d"] == vcon.execute(CURRENT, [x["repo_name"]]).fetchone()[0]


def test_no_current_30_day_count_is_missing_in_this_release(vcon):
    # so no NULL can turn into a 0 here; tests/test_fastpath.py checks that a NULL stays NULL
    assert vcon.execute("SELECT count(*) FROM repo_trends WHERE status IN ('hot', 'seed') "
                        "AND stars_30d IS NULL").fetchone()[0] == 0


def test_the_homepage_questions_on_the_release(vcon):
    assert (fastpath.match(CHIP_AGENTS, vcon).kind, fastpath.match(CHIP_PYTHON, vcon).kind) == \
        ("area_ranking", "language_ranking")
    assert fastpath.match("What is uv?", vcon) is None and fastpath.match("Compare vLLM and Ollama.", vcon) is None
