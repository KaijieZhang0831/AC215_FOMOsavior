"""Fixed queries for structured questions (agent/fastpath.py): which questions take them, which go to the planner,
what the SQL returns, and how workflow.run and the API use them. A synthetic snapshot and scripted LLMs; no
network and no credentials. tests/test_v3_data.py runs the same checks on the real release when it is present."""
import json
import logging
from pathlib import Path

import duckdb
import pytest
from fastapi.testclient import TestClient

from agent import areas, fastpath, sqlguard
from agent.api import STOPPED_ANSWER, create_app
from agent.contracts import AgentResponse
from agent.fakes import build_fake_db
from agent.llm import get_llm
from agent.memory import SessionMemory
from agent.retrieval import FakeRetriever
from agent.workflow import run

ROOT = Path(__file__).resolve().parents[3]
HOMEPAGE = ROOT / "src" / "frontend" / "src" / "components" / "QuestionBox.jsx"
CHIP_AGENTS = "Which AI agent frameworks gained the most stars in the past 30 days?"
CHIP_PYTHON = "Which Python projects have gained the most stars in the past 30 days?"
COUNT_AGENTS = "How many repositories are tracked in the AI agents and agent frameworks area?"
MEASURED = "2026-10-14 01:30:00"

# repo_id, name, repos.domain (the first area it was filed under), language,
# then its repo_trend rows: (area, status, stars, stars_30d, measured_at)
REPOS = [
    (100, "org/alpha", "coding-assistants", "Python", [("llm-agents", "hot", 1000, 500, MEASURED),
                                                       ("coding-assistants", "retained", 900, 9999, "2026-06-01")]),
    (101, "org/beta", "llm-agents", "Go", [("llm-agents", "hot", 800, None, MEASURED)]),          # not measured
    (102, "org/gamma", "llm-agents", "Python", [("llm-agents", "retained", 700, 7777, "2026-05-01")]),
    (103, "org/delta", "llm-app-frameworks", "Python", [("llm-app-frameworks", "hot", 600, 450, MEASURED)]),
    (104, "org/eps", "llm-agents", "Rust", [("llm-agents", "seed", None, 300, MEASURED)]),      # a seed: no total here
    (105, "org/zeta", "llm-agents", "Python", [("llm-agents", "hot", 500, 300, MEASURED)]),     # ties with org/eps
    (106, "org/multi", "multi-agent", "Python", [("multi-agent", "hot", 400, 200, MEASURED),
                                                 ("agent-harness", "hot", 400, 200, MEASURED)]),
] + [(107 + i, f"py/p{i + 1:02d}", "local-first-sync", "Python",
      [("local-first-sync", "hot", 100 + i, 10 * (i + 1), MEASURED)]) for i in range(12)]


@pytest.fixture(scope="module")
def trends_db(tmp_path_factory):
    path = build_fake_db(tmp_path_factory.mktemp("trends") / "fomo.duckdb")
    with duckdb.connect(str(path)) as c:
        for rid, name, domain, lang, rows in REPOS:
            c.execute("INSERT INTO repo_meta VALUES (?, ?, ?, ?, NULL, now())", [rid, name, domain, lang])
            for area, status, stars, s30, at in rows:
                c.execute("INSERT INTO repo_trend VALUES (?, ?, ?, NULL, ?, ?, false, ?, ?, ?)",
                          [rid, area, status, stars, s30, lang, f"{name} does things", at])
        # the seed's total comes from the repo's latest snapshot, as on the Trends page
        c.execute("INSERT INTO repo_snapshots VALUES (104, '2026-10-14 06:00', 5000, NULL, NULL, false, NULL)")
    return path


@pytest.fixture
def tcon(trends_db):
    c = sqlguard.connect_readonly(trends_db)
    yield c
    c.close()


def routed(question, con):
    r = fastpath.match(question, con)
    return r and (r.kind, r.target)


# ---------- which questions take a fixed query ----------

def test_the_homepage_questions(tcon):
    examples = HOMEPAGE.read_text(encoding="utf-8")
    for q in (CHIP_AGENTS, CHIP_PYTHON, "What is uv?", "Compare vLLM and Ollama."):
        assert f'"{q}"' in examples                       # still the questions the homepage offers
    assert routed(CHIP_AGENTS, tcon) == ("area_ranking", "llm-agents")
    assert routed(CHIP_PYTHON, tcon) == ("language_ranking", "Python")
    assert routed("What is uv?", tcon) is None and routed("Compare vLLM and Ollama.", tcon) is None


@pytest.mark.parametrize("question, expected", [
    (COUNT_AGENTS, ("area_count", "llm-agents")),
    ("How many repos does the Multi-agent systems area track?", ("area_count", "multi-agent")),
    ("How many projects are in llm-agents?", ("area_count", "llm-agents")),                    # the id
    ("how many repositories are tracked in AI agents and agent frameworks", ("area_count", "llm-agents")),
    ("Which projects in AI agents and agent frameworks gained the most stars in the past 30 days?",
     ("area_ranking", "llm-agents")),                                                         # Browse areas example
    ("Which projects in Local-first and sync gained the most stars in the past 30 days?",
     ("area_ranking", "local-first-sync")),
    ("Which repos in the Multi-agent systems area have gained the most stars in the last 30 days?",
     ("area_ranking", "multi-agent")),
    ("Which agent harnesses and runtimes gained the most stars in the past 30 days?", ("area_ranking", "agent-harness")),
    ("which ai agent frameworks gained the most stars in the past 30 days", ("area_ranking", "llm-agents")),
    ("Which AI agent frameworks gained the most stars in the past 30 days？", ("area_ranking", "llm-agents")),
    ("Which agent frameworks and AI agents projects gained the most GitHub stars over the past 30 days?",
     ("area_ranking", "llm-agents")),                                                         # same words, any order
    ("What Rust repos gained the most stars in the last 30 days?", ("language_ranking", "Rust")),
])
def test_names_ids_and_reliable_variants(tcon, question, expected):
    assert routed(question, tcon) == expected


@pytest.mark.parametrize("question", [
    # more than one area could be meant
    "Which agent frameworks gained the most stars in the past 30 days?",
    "Which AI agents gained the most stars in the past 30 days?",
    # an extra condition, a second area, an area and a language: the planner decides
    "Which Python AI agent frameworks gained the most stars in the past 30 days?",
    "Which AI agent frameworks written in Python gained the most stars in the past 30 days?",
    "Which AI agent frameworks not written in Python gained the most stars in the past 30 days?",
    "Which non-Python AI agent frameworks gained the most stars in the past 30 days?",
    "Which AI agent frameworks gained the most stars in the past 30 days, excluding org/alpha?",
    "Which AI agent frameworks other than org/alpha gained the most stars in the past 30 days?",
    "Which AI agents and agent frameworks or Multi-agent systems projects gained the most stars in the past 30 days?",
    "How many repositories are tracked in the AI agents and agent frameworks and Multi-agent systems areas?",
    "How many Python repositories are tracked in the AI agents and agent frameworks area?",
    "How many repositories are tracked in the AI agents and agent frameworks area since October?",
    "Which top 3 AI agent frameworks gained the most stars in the past 30 days?",
    # another metric or time window
    "Which AI agent frameworks gained the most stars in the past 7 days?",
    "Which AI agent frameworks gained the most forks in the past 30 days?",
    "Which AI agent frameworks gained the most stars this month?",
    "Which AI agent frameworks have the most stars?",
    # follow-ups, other questions, other languages
    "And the next five?",
    "Which of them gained the most stars in the past 30 days?",
    "How many stars does uv have?",
    "哪些 AI agent 框架在过去 30 天获得的 star 最多？",
    # an area or language this database does not hold
    "Which projects in World models gained the most stars in the past 30 days?",
    "Which COBOL projects gained the most stars in the past 30 days?",
    # text that tries to become SQL
    "Which projects in llm-agents' OR '1'='1 gained the most stars in the past 30 days?",
    "How many repositories are tracked in the llm-agents'; DROP TABLE repo_trend; -- area?",
    "Which " + "very " * 60 + "AI agent frameworks gained the most stars in the past 30 days?",
])
def test_anything_else_goes_to_the_planner(tcon, question):
    assert fastpath.match(question, tcon) is None


def test_values_in_the_sql_come_from_the_database(tcon):
    assert fastpath._lit("O'Reilly") == "'O''Reilly'"
    held = {a for (a,) in tcon.execute("SELECT DISTINCT area FROM repo_trends").fetchall()}
    langs = {lang for (lang,) in tcon.execute("SELECT DISTINCT language FROM repo_trends").fetchall()}
    for q in (CHIP_AGENTS, CHIP_PYTHON, COUNT_AGENTS):
        r = fastpath.match(q, tcon)
        assert r.target in held | langs and f"= '{r.target}'" in r.sql
        sqlguard.check(r.sql)                                    # one read-only SELECT
    with pytest.raises(ValueError):
        fastpath.ranking_sql()


def all_areas_db(path: Path) -> Path:
    """One hot repo in each of the 63 areas of config/areas.yaml."""
    build_fake_db(path)
    with duckdb.connect(str(path)) as c:
        for i, a in enumerate(areas.load()):
            c.execute("INSERT INTO repo_meta VALUES (?, ?, ?, 'Python', NULL, now())", [1000 + i, f"o/r{i}", a.id])
            c.execute("INSERT INTO repo_trend VALUES (?, ?, 'hot', 1, 10, 5, false, 'Python', 'd', ?)",
                      [1000 + i, a.id, MEASURED])
    return path


def test_every_area_is_found_by_its_website_name_and_its_id(tmp_path):
    page = json.loads((ROOT / "src" / "frontend" / "src" / "domains.json").read_text(encoding="utf-8"))["domains"]
    assert len(page) == 63
    with sqlguard.connect_readonly(all_areas_db(tmp_path / "fomo.duckdb")) as c:
        for d in page:
            # the example question the Browse areas list puts in the question field, word for word
            assert routed(d["example"], c) == ("area_ranking", d["id"]), d["example"]
            assert routed(f"How many repositories are tracked in the {d['name']} area?", c) == ("area_count", d["id"])
            assert routed(f"Which repos in the {d['id']} area gained the most stars in the past 30 days?", c) == \
                ("area_ranking", d["id"])


def test_the_63_names_have_different_words():
    # so "the same words as a name" never fits two areas (ambiguity would send the question to the planner anyway)
    sets = [fastpath.words(a.name) for a in areas.load()]
    assert len(set(sets)) == 63
    assert [a.id for a in areas.load() if fastpath.words(a.name) == fastpath.words("AI agent frameworks")] == ["llm-agents"]


# ---------- what the fixed queries return ----------

def rows_of(question, con):
    r = fastpath.match(question, con)
    res = sqlguard.run(con, r.sql)
    return [dict(zip(res.columns, row)) for row in res.rows]


def test_area_ranking_is_the_latest_ranking_one_row_per_repo(tcon):
    rows = rows_of(CHIP_AGENTS, tcon)
    # retained org/gamma (7777, stale) and org/delta (another area) are out; the seed is in; NULL stays NULL, last;
    # the 300 tie is broken by name
    assert [(r["repo_name"], r["stars_30d"]) for r in rows] == [
        ("org/alpha", 500), ("org/eps", 300), ("org/zeta", 300), ("org/beta", None)]
    assert rows[1]["stars_total"] == 5000           # the seed's total from repos (repo_trend has none)
    assert rows[0]["stars_total"] == 1000           # no snapshot: the ranking's own total


def test_language_ranking_uses_current_counts_dedupes_and_stops_at_ten(tcon):
    rows = rows_of(CHIP_PYTHON, tcon)
    assert len(rows) == fastpath.TOP == 10
    assert [r["repo_name"] for r in rows][:4] == ["org/alpha", "org/delta", "org/zeta", "org/multi"]
    assert rows[0]["stars_30d"] == 500              # the latest count, not the 9999 its retained row keeps
    assert rows[3]["areas"] == "agent-harness, multi-agent"    # one row, both areas it is ranked in
    assert len({r["repo_name"] for r in rows}) == 10
    s30 = [r["stars_30d"] for r in rows]
    assert s30 == sorted(s30, reverse=True)
    assert "org/gamma" not in {r["repo_name"] for r in rows}       # retained only


def test_language_ranking_matches_an_independent_query(tcon):
    reference = tcon.execute("""
        WITH cur AS (SELECT repo_name, stars_30d FROM repo_trends WHERE language = 'Python' AND status <> 'retained')
        SELECT repo_name, max(stars_30d) AS s FROM cur GROUP BY repo_name ORDER BY s DESC NULLS LAST, repo_name LIMIT 10
    """).fetchall()
    assert [(r["repo_name"], r["stars_30d"]) for r in rows_of(CHIP_PYTHON, tcon)] == [tuple(x) for x in reference]


def test_area_count_is_the_browse_areas_count_not_repos_domain(tcon):
    (row,) = rows_of(COUNT_AGENTS, tcon)
    website = tcon.execute("SELECT count(DISTINCT repo_name) FROM repo_trends WHERE area = 'llm-agents' "
                           "AND status IN ('hot', 'seed', 'retained')").fetchone()[0]   # training/domains.py
    first_area = tcon.execute("SELECT count(*) FROM repos WHERE domain = 'llm-agents'").fetchone()[0]
    assert row["repos_tracked"] == website == 5 and first_area == 4   # org/alpha was filed under another area first
    assert (row["in_latest_ranking"], row["retained_from_past_year"]) == (4, 1)


# ---------- workflow.run ----------

class ScriptedLLM:
    def __init__(self, *replies):
        self.replies, self.prompts = list(replies), []

    def __call__(self, prompt):
        self.prompts.append(prompt)
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return r if isinstance(r, str) else json.dumps(r)


class CountingRetriever(FakeRetriever):
    def __init__(self):
        super().__init__()
        self.calls = 0

    def retrieve(self, question, k):
        self.calls += 1
        return super().retrieve(question, k)


def test_a_routed_question_has_no_retrieval_and_no_planner_call(tcon):
    llm, retriever, memory = ScriptedLLM({"answer": "org/alpha leads"}), CountingRetriever(), SessionMemory()
    r = run(CHIP_AGENTS, tcon, llm=llm, retriever=retriever, memory=memory)
    assert r.behavior == "answer" and r.answer == "org/alpha leads" and r.error is None
    assert [p.split("\n")[0] for p in llm.prompts] == ["TASK: answer"]       # 0 planner calls
    assert retriever.calls == 0 and r.trace.retrieved_ids == [] and r.sources == []
    assert r.trace.route == "area_ranking" and r.trace.llm_calls == 1 and r.trace.sql_attempts == 1
    assert set(r.trace.steps_ms) == {"query", "schema", "answer"}             # the page's usual step names
    assert r.sql == fastpath.match(CHIP_AGENTS, tcon).sql and r.table.rows[0][0] == "org/alpha"
    assert "30 days to 2026-10-14" in r.definition and "AI agents and agent frameworks (llm-agents)" in r.definition
    assert r.data_window.end == "2026-10-14"
    assert "Definition used: Stars gained in the 30 days" in llm.prompts[0] and "repo_name=org/alpha" in llm.prompts[0]
    assert memory.get(r.session_id)[0].sql == r.sql                         # remembered like any answer
    AgentResponse.model_validate_json(r.model_dump_json())


def test_other_questions_go_through_the_planner_as_before(tcon):
    llm = ScriptedLLM({"behavior": "answer", "sql": "SELECT 1 AS x", "definition": "d", "message": "",
                       "context_ids": []}, {"answer": "one"})
    r = run("What is uv?", tcon, llm=llm, retriever=CountingRetriever())
    assert [p.split("\n")[0] for p in llm.prompts] == ["TASK: plan", "TASK: answer"]
    assert r.trace.route == "planner" and "plan" in r.trace.steps_ms
    # the planner now sees the areas by name and how they are counted
    assert "  llm-agents = AI agents and agent frameworks: " in llm.prompts[0]
    assert "repos.domain is only the first area" in llm.prompts[0]


def test_the_fast_path_can_be_switched_off(tcon):
    llm = ScriptedLLM({"behavior": "refuse", "sql": "", "definition": "", "message": "no", "context_ids": []})
    r = run(CHIP_AGENTS, tcon, llm=llm, fast_path=False)
    assert llm.prompts[0].startswith("TASK: plan") and r.trace.route == "planner"


def test_a_failed_answer_call_writes_the_rows_out_and_says_so(tcon):
    r = run(CHIP_AGENTS, tcon, llm=ScriptedLLM(TimeoutError("the read operation timed out")))
    assert r.behavior == "answer" and r.error is None and "TimeoutError" in r.trace.answer_error
    assert r.answer.startswith(fastpath.HEAD)           # not the model's text, and it says so
    assert "1. org/alpha +500; 2. org/eps +300; 3. org/zeta +300; 4. org/beta (30-day gain not measured)" in r.answer
    assert "+0" not in r.answer                          # a NULL count is not written as zero
    r = run(COUNT_AGENTS, tcon, llm=ScriptedLLM("not json"))
    assert r.answer == (f"{fastpath.HEAD}: 5 repositories are tracked in the area AI agents and agent frameworks "
                        f"(llm-agents) (4 in the latest 30-day ranking, 1 retained from the past 12 months), as of 2026-10-14.")
    r = run(CHIP_PYTHON, tcon, llm=ScriptedLLM({"no": "answer"}))
    assert r.answer.startswith(f"{fastpath.HEAD}: the 10 Python repos that gained the most stars in the 30 days to "
                               f"2026-10-14: 1. org/alpha +500;")


def test_a_fixed_query_that_fails_leaves_the_question_to_the_planner(tcon, monkeypatch):
    broken = fastpath.Route("area_count", "SELECT nope FROM nowhere", "llm-agents", "x")
    monkeypatch.setattr(fastpath, "match", lambda q, con: broken)
    llm = ScriptedLLM({"behavior": "refuse", "sql": "", "definition": "", "message": "no", "context_ids": []})
    r = run(COUNT_AGENTS, tcon, llm=llm)
    assert llm.prompts[0].startswith("TASK: plan") and r.trace.route == "planner" and "plan" in r.trace.steps_ms


def test_the_offline_fake_llm_answers_routed_questions(tcon):
    for q in (CHIP_AGENTS, CHIP_PYTHON, COUNT_AGENTS):
        r = run(q, tcon, llm=get_llm("fake"))
        assert r.behavior == "answer" and r.answer.startswith("[fake LLM] The query returned") and r.trace.llm_calls == 1


# ---------- the API ----------

class Refusal(Exception):
    def __init__(self, code, message):
        super().__init__(f"{code} {message}")
        self.code, self.message = code, message


def test_ask_answers_a_chip_with_one_model_call_and_logs_the_route(trends_db, caplog):
    calls = []
    fake = get_llm("fake")
    client = TestClient(create_app(db_path=trends_db, llm=lambda p: calls.append(p) or fake(p), retriever=FakeRetriever()))
    with caplog.at_level(logging.INFO, logger="agent.api"):
        body = client.post("/ask", json={"question": CHIP_AGENTS}).json()
    assert body["behavior"] == "answer" and body["trace"]["route"] == "area_ranking" and body["trace"]["llm_calls"] == 1
    assert len(calls) == 1 and body["sql"].startswith("SELECT t.repo_name") and body["definition"]
    assert body["table"]["rows"][0][0] == "org/alpha"
    entry = next(r for r in caplog.records if getattr(r, "fields", {}).get("event") == "ask")
    assert entry.fields["route"] == "area_ranking" and entry.fields["llm_calls"] == 1


def test_a_403_on_a_routed_question_still_stops_the_model(trends_db):
    calls = []

    def refusing(prompt):
        calls.append(prompt)
        raise Refusal(403, "Request rejected in accordance with our terms of use and policies.")
    client = TestClient(create_app(db_path=trends_db, llm=refusing, retriever=FakeRetriever()))
    first = client.post("/ask", json={"question": CHIP_AGENTS}).json()
    assert first["behavior"] == "answer" and first["answer"].startswith(fastpath.HEAD)   # the rows, said to be rows
    assert client.get("/health").json()["model_stopped"]["step"] == "answer"
    later = client.post("/ask", json={"question": COUNT_AGENTS}).json()
    assert later["behavior"] == "error" and later["answer"] == STOPPED_ANSWER and len(calls) == 1
