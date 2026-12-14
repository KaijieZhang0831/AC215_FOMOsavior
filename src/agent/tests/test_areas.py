"""The area taxonomy the agent ships (agent/areas.py): the same file as config/areas.yaml, the same names as the
website, packaged inside the agent image, and shown to the planner with how areas are counted. No network."""
import json
import re
from pathlib import Path

import duckdb

import agent
from agent import areas
from agent.fakes import build_fake_db
from agent.schema_context import AREA_RULES, describe

ROOT = Path(__file__).resolve().parents[3]
CONFIG = ROOT / "config" / "areas.yaml"
DOMAINS_JSON = ROOT / "src" / "frontend" / "src" / "domains.json"   # the website's list (training/domains.py)


def test_the_packaged_file_is_config_areas_yaml():
    # the image is built from src/agent alone, so the agent reads a copy; this test keeps it the same file
    packaged = areas.AREAS_FILE.read_text(encoding="utf-8").replace("\r\n", "\n")
    assert packaged == CONFIG.read_text(encoding="utf-8").replace("\r\n", "\n"), (
        "config/areas.yaml changed: cp config/areas.yaml src/agent/agent/data/areas.yaml")


def test_63_areas_named_as_the_website_names_them():
    loaded = areas.load()
    page = json.loads(DOMAINS_JSON.read_text(encoding="utf-8"))["domains"]
    assert len(loaded) == 63
    assert [(a.id, a.name, a.description) for a in loaded] == [(d["id"], d["name"], d["description"]) for d in page]
    assert areas.by_id()["llm-agents"].name == "AI agents and agent frameworks"
    assert areas.by_id()["llm-app-frameworks"].name == "Frameworks for building LLM applications"


def test_the_name_rule_is_the_one_of_training_domains():
    assert areas.page_name("x-y", "Name here - the rest - more") == "Name here"
    assert areas.page_name("x-y", "") == "x y"
    assert areas.Area("a", "A", "A - b, c").detail == "b, c" and areas.Area("a", "A", "A").detail == ""


def test_a_missing_file_means_no_names_not_a_failure(tmp_path):
    assert areas.load(str(tmp_path / "nope.yaml")) == ()


def test_the_file_is_inside_the_package_the_image_copies():
    # src/agent/Dockerfile: COPY agent ./agent, so every file under agent/ is in the image (checked with
    # docker build in the hotfix record as well); the wheel takes the whole package too (pyproject.toml)
    assert areas.AREAS_FILE.relative_to(Path(agent.__file__).resolve().parent) == Path("data/areas.yaml")
    dockerfile = (ROOT / "src" / "agent" / "Dockerfile").read_text(encoding="utf-8")
    assert re.search(r"^COPY agent \./agent$", dockerfile, re.M)


def taxonomy_db(path: Path) -> Path:
    """The synthetic snapshot, with repos in three real areas: one of them tracked in two areas."""
    build_fake_db(path)
    with duckdb.connect(str(path)) as c:
        c.execute("INSERT INTO repo_meta VALUES (50, 'a/agent', 'coding-assistants', 'Python', NULL, now()), "
                  "(51, 'b/frame', 'llm-app-frameworks', 'Python', NULL, now())")
        c.execute("INSERT INTO repo_trend VALUES (50, 'llm-agents', 'hot', 1, 10, 5, false, 'Python', 'x', '2026-10-14'), "
                  "(50, 'coding-assistants', 'retained', NULL, 10, 99, false, 'Python', 'x', '2026-09-01'), "
                  "(51, 'llm-app-frameworks', 'hot', 1, 10, 4, false, 'Python', 'y', '2026-10-14')")
    return path


def test_describe_names_each_area_and_says_how_areas_are_counted(tmp_path):
    with duckdb.connect(str(taxonomy_db(tmp_path / "fomo.duckdb")), read_only=True) as c:
        text = describe(c)
    assert "  llm-agents = AI agents and agent frameworks: autonomous task execution, tool use, multi-agent systems" in text
    assert "  llm-app-frameworks = Frameworks for building LLM applications: " in text
    assert "  python-packaging\n" in text            # an id the file does not name is still listed
    assert AREA_RULES in text
    # the website's count, and the warning against the first-area column the planner used to count with
    assert "count(DISTINCT repo_name) FROM repo_trends WHERE area = '<id>' AND status IN ('hot', 'seed', 'retained')" in text
    assert "repos.domain is only the first area a repo was filed under: never use it to count or filter" in text
    assert "Domains in the database (repos.domain)" not in text
    # areas follow the file's order (llm-agents comes before coding-assistants and llm-app-frameworks there)
    assert text.index("  llm-agents =") < text.index("  coding-assistants =") < text.index("  llm-app-frameworks =")
