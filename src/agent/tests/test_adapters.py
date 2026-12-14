"""Adapters to the other services, using the formats their code produces today:

  src/rag     rag.retrieve.retrieve(query, top_k) -> [{text, source, section, distance}]
  src/corpus  data/docs.jsonl (publish.py); hot lists come from repo_trends (SQL), not hot.json
  rubric benchmarks (benchmark/questions/questions_ms2_kaijie.json)
"""
import json
import sys
import threading
import types
from contextlib import contextmanager
from datetime import date
from http.server import BaseHTTPRequestHandler, HTTPServer

import duckdb
import pytest

from agent.evaluate import evaluate
from agent.fakes import SCHEMA, build_fake_db
from agent.retrieval import CorpusRetriever, HttpRetriever, RagRetriever, get_retriever, to_chunk
from agent.rubric import is_rubric
from agent.schema_context import data_window, describe, measured_star_days, star_coverage_note, star_history_start
from agent.workflow import run

TODAY = date(2026, 10, 15)

RAG_RESULT = {"text": "Absolute growth: stars_end - stars_start", "source": "metrics.md",
              "section": "Star Growth", "distance": 0.25}


def corpus_doc(doc_id, doc_type, repo, title, text, domain="python-tooling", url=None):
    """A docs.jsonl line exactly as corpus/publish.py writes it (SELECT * FROM doc + parsed meta)."""
    return {"doc_id": doc_id, "doc_type": doc_type, "source": "hn" if doc_type == "hn_story" else "github",
            "source_url": url or f"https://github.com/{repo}", "repo_id": 1, "repo_name": repo,
            "domain": domain, "title": title, "text": text, "lang": "en", "n_chars": len(text),
            "event_time": "2026-10-01 12:00:00", "valid_from": "2026-10-16 07:00:00", "valid_to": None,
            "content_hash": "abc", "fetch_id": "f1", "meta": {"stars": 100}}


@pytest.fixture
def corpus_dir(tmp_path):
    docs = [corpus_doc("gh_readme:1", "readme", "astral-sh/uv", "uv README",
                       "uv is an extremely fast Python package and project manager, written in Rust. " * 3),
            corpus_doc("gh_release:2:v1.0", "release_note", "lightpanda-io/browser", "v1.0",
                       "Headless browser for AI agents: first stable release with a faster DOM. " * 3,
                       domain="llm-agents"),
            corpus_doc("hn_story:3", "hn_story", "firecrawl/firecrawl", "Show HN: Firecrawl",
                       "Discussion of turning websites into LLM-ready markdown for agents. " * 3,
                       domain="llm-agents", url="https://news.ycombinator.com/item?id=3")]
    (tmp_path / "docs.jsonl").write_text("".join(json.dumps(d) + "\n" for d in docs))
    hot = {"generated_at": "2026-10-16 07:29:03", "hot": {
        "llm-agents": [
            {"rank": 1, "repo_name": "lightpanda-io/browser", "stars": 18800, "stars_30d": 16800, "burst": True,
             "language": "Zig", "description": "Headless browser for AI agents", "first_seen": "2026-10-01"},
            {"rank": 2, "repo_name": "firecrawl/firecrawl", "stars": 192000, "stars_30d": 11500, "burst": False,
             "language": "TypeScript", "description": "Turn websites into LLM-ready data", "first_seen": "2026-09-01"}],
        "python-tooling": [
            {"rank": 1, "repo_name": "astral-sh/uv", "stars": 90000, "stars_30d": 3000, "burst": False,
             "language": "Rust", "description": "Python package manager", "first_seen": "2026-09-01"}]}}
    (tmp_path / "hot.json").write_text(json.dumps(hot))  # published too, but the agent does not read it
    return tmp_path


# ---------- format mapping ----------

def test_rag_result_maps_to_chunk_with_a_stable_id():
    c1, c2 = to_chunk(RAG_RESULT), to_chunk(dict(RAG_RESULT))
    assert c1.id == c2.id and c1.id.startswith("rag:")
    assert c1.score == 0.75 and c1.source == "knowledge" and c1.title == "metrics.md > Star Growth"
    assert c1.metadata["distance"] == 0.25


def test_rag_result_keeps_an_id_if_one_is_added_later():
    assert to_chunk({**RAG_RESULT, "chunk_id": "abc123"}).id == "abc123"


def test_rag_result_with_its_document_fields_gets_link_and_repo():
    # what src/rag's index stores per chunk (rag/index.py), in case retrieve() passes it on
    d = {"text": "Repository: astral-sh/uv\n\npip install uv", "source": "github", "section": "Installation",
         "distance": 0.2, "doc_id": "gh_readme:1", "doc_type": "readme", "title": "uv README",
         "source_url": "https://github.com/astral-sh/uv", "repo_id": 1, "repo_name": "astral-sh/uv",
         "domain": "python-tooling", "event_time": "", "content_hash": "abc", "chunk_index": 0}
    c = to_chunk(d)
    assert (c.source, c.title, c.url, c.repo, c.score) == (
        "readme", "uv README > Installation", "https://github.com/astral-sh/uv", "astral-sh/uv", 0.8)
    assert c.metadata["origin"] == "github" and "event_time" not in c.metadata  # "" means missing
    other = to_chunk({**d, "section": "Usage", "text": "uv run app.py", "source_url": ""})
    assert c.id.startswith("gh_readme:1:") and other.id != c.id  # one id per chunk, not per document
    assert other.url is None


def test_corpus_doc_maps_to_chunk_and_is_clipped():
    d = corpus_doc("gh_readme:1", "readme", "astral-sh/uv", "uv README", "word " * 1000)
    c = to_chunk(d)
    assert (c.id, c.source, c.repo, c.url) == ("gh_readme:1", "readme", "astral-sh/uv", "https://github.com/astral-sh/uv")
    assert c.metadata["domain"] == "python-tooling" and c.metadata["origin"] == "github"
    assert len(c.text) <= 1502 and c.text.endswith("…")


# ---------- corpus (Kaijie) ----------

def test_hot_lists_are_not_retrieved(corpus_dir):
    # hot.json ranks only topic-search hits (seeds get no rank) and a retrieved list covers one area,
    # so "what is hot" questions go to SQL over repo_trends instead
    hits = CorpusRetriever(corpus_dir).retrieve("Are there any good open-source agent projects right now?", k=3)
    assert hits and not [c for c in hits if c.source == "hot_list" or c.id.startswith("hot:")]


def test_project_question_gets_its_documents(corpus_dir):
    hits = CorpusRetriever(corpus_dir).retrieve("What is uv?", k=2)
    assert hits[0].id == "gh_readme:1"


def test_corpus_retriever_from_env(corpus_dir, monkeypatch):
    monkeypatch.setenv("FOMO_RETRIEVER", "corpus")
    monkeypatch.setenv("FOMO_CORPUS_DIR", str(corpus_dir))
    assert get_retriever().name == "corpus"


def test_corpus_retriever_says_what_is_missing(tmp_path):
    with pytest.raises(FileNotFoundError, match="corpus daemon"):
        CorpusRetriever(tmp_path)


def test_hot_questions_use_repo_trends_where_a_seed_can_lead(con):
    sql = ("SELECT repo_name, max(stars_30d) AS stars_30d FROM repo_trends WHERE status IN ('hot', 'seed') "
           "GROUP BY repo_name ORDER BY stars_30d DESC")
    replies = iter([{"behavior": "answer", "sql": sql, "message": "", "context_ids": [],
                     "definition": "stars_30d as measured 2026-10-14"}, {"answer": "pdm leads"}])
    prompts = []

    def llm(p):
        prompts.append(p)
        return json.dumps(next(replies))
    r = run("Which projects gained the most stars in the past 30 days?", con, llm=llm, today=TODAY)
    assert r.table.rows[0] == ["pdm-project/pdm", 120]           # a seed: no rank, but it gained the most
    assert "old/deaddb" not in {row[0] for row in r.table.rows}   # retained: its stars_30d is stale
    assert "rank by stars_30d (not rank)" in prompts[0]           # what the planner is told about the view


# ---------- rag (Monica) ----------

def test_rag_retriever_calls_rag_retrieve(monkeypatch):
    calls = []
    fake = types.ModuleType("rag.retrieve")
    fake.retrieve = lambda query, top_k=3: calls.append((query, top_k)) or [RAG_RESULT]
    monkeypatch.setitem(sys.modules, "rag", types.ModuleType("rag"))
    monkeypatch.setitem(sys.modules, "rag.retrieve", fake)
    chunks = RagRetriever().retrieve("how is star growth measured", k=4)
    assert calls == [("how is star growth measured", 4)] and chunks[0].title == "metrics.md > Star Growth"


def test_rag_retriever_explains_how_to_install(monkeypatch):
    monkeypatch.setitem(sys.modules, "rag.retrieve", None)  # makes the import fail
    with pytest.raises(RuntimeError, match="with-editable src/rag"):
        RagRetriever()


@contextmanager
def serve_json(body):
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            data = json.dumps(body).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()


@pytest.mark.parametrize("body", [[RAG_RESULT], {"results": [RAG_RESULT]}], ids=["list", "results"])
def test_http_retriever_accepts_rag_shaped_responses(body):
    with serve_json(body) as url:
        assert HttpRetriever(url).retrieve("q")[0].title == "metrics.md > Star Growth"


# ---------- partial behavior ----------

def test_partial_answers_and_passes_the_limits_to_the_answer_step(con):
    replies = iter([{"behavior": "partial", "sql": "SELECT repo_name FROM repos WHERE domain = 'rust-database'",
                     "message": "GitHub stars are not usage", "definition": "", "context_ids": []},
                    {"answer": "partial answer"}])
    prompts = []

    def llm(p):
        prompts.append(p)
        return json.dumps(next(replies))
    r = run("Is everyone switching databases?", con, llm=llm, today=TODAY)
    assert r.behavior == "partial" and len(r.table.rows) == 4 and r.answer == "partial answer"
    assert "partial answer. Say clearly what the data cannot tell: GitHub stars are not usage" in prompts[1]


def test_describe_lists_the_areas_from_the_data(con):
    # the fake database's two areas are not in config/areas.yaml, so they are listed without a name
    text = describe(con)
    assert ("Areas in the database (repo_trends.area holds the id; the website shows the name):\n"
            "  python-packaging\n  rust-database\n") in text
    assert "repos.domain is only the first area a repo was filed under" in text


def test_data_window_is_not_stretched_by_one_repo_with_old_events(tmp_path):
    # a quiet repo's GitHub events feed can reach back years (pip's goes to 2022)
    path = build_fake_db(tmp_path / "fomo.duckdb")
    with duckdb.connect(str(path)) as c:
        c.execute("INSERT INTO repo_events VALUES ('old', 13, 'PushEvent', NULL, NULL, '2022-07-18')")
        assert c.execute("SELECT min(date) FROM repo_daily_metrics").fetchone()[0] == date(2022, 7, 18)
        assert data_window(c) == (date(2026, 4, 1), date(2026, 10, 14))
    with duckdb.connect() as empty:
        empty.execute(SCHEMA.read_text())
        assert data_window(empty) == (None, None)  # before the first export


def test_describe_says_which_metrics_are_not_collected(con, tmp_path):
    # the corpus's export (src/corpus/corpus/metrics_db.py) has releases, but no pushes, merged PRs,
    # PyPI or creation dates yet
    full = describe(con)
    assert "repo_daily_metrics.prs_merged" not in full and "repos.created_at" not in full
    path = build_fake_db(tmp_path / "fomo.duckdb")
    with duckdb.connect(str(path)) as c:
        c.execute("DELETE FROM repo_events WHERE type <> 'ReleaseEvent'")
        c.execute("DELETE FROM pypi_daily_downloads")
        c.execute("UPDATE repo_meta SET created_at = NULL")
        line = next(s for s in describe(c).splitlines() if s.startswith("Not collected"))
    for name in ("pypi_daily_downloads", "repo_daily_metrics.pushes", "repo_daily_metrics.prs_merged",
                 "repos.created_at"):
        assert name in line
    assert "repo_daily_metrics.releases" not in line and "never report them as 0" in line


def test_describe_says_when_daily_star_counts_start(con, tmp_path):
    # the 2026-10-28 export: activity from March, star snapshots only from 2026-10-21 (first change 10-23),
    # so stars_new reads 0 on every earlier day; the planner must not report those days as "no stars"
    assert star_history_start(con) == date(2026, 4, 2)          # fake snapshot: stars from the start
    assert "only measured from" not in describe(con)
    path = build_fake_db(tmp_path / "fomo.duckdb")
    with duckdb.connect(str(path)) as c:
        # star snapshots begin 09-21; repo_stars_daily (a view over them) has NULL there and changes from 09-22
        c.execute("DELETE FROM repo_snapshots WHERE CAST(fetched_at AS DATE) < DATE '2026-09-21'")
        assert data_window(c)[0] == date(2026, 4, 1)               # activity still starts in April
        assert c.execute("SELECT sum(stars_new) FROM repo_daily_metrics WHERE date < '2026-09-21'").fetchone()[0] == 0
        note = next(s for s in describe(c).splitlines() if "only measured from" in s)
    assert note.startswith("repo_daily_metrics.stars_new is only measured from 2026-09-22")
    assert "repo_trends.stars_30d" in note and "never sum stars_new over earlier days" in note


def test_star_history_start_after_a_collection_gap(tmp_path):
    # collection paused for weeks (e.g. 2026-10-20 to 2026-12-13): stars_new reads 0 over the gap, so the
    # note must point at the run after it, not at the first measured day before it
    path = build_fake_db(tmp_path / "fomo.duckdb")
    with duckdb.connect(str(path)) as c:
        c.execute("DELETE FROM repo_snapshots WHERE CAST(fetched_at AS DATE) BETWEEN DATE '2026-06-01' AND DATE '2026-09-20'")
        assert star_history_start(c) == date(2026, 9, 22)          # 09-21 follows the gap (NULL), changes from 09-22
        note = next(s for s in describe(c).splitlines() if "only measured from" in s)
    assert note.startswith("repo_daily_metrics.stars_new is only measured from 2026-09-22")


def test_describe_points_to_stars_30d_when_daily_stars_are_not_collected(tmp_path):
    path = build_fake_db(tmp_path / "fomo.duckdb")
    with duckdb.connect(str(path)) as c:
        c.execute("DELETE FROM repo_snapshots")                   # no star snapshots at all
        text = describe(c)
    assert "repo_daily_metrics.stars_new" in next(s for s in text.splitlines() if s.startswith("Not collected"))
    hint = next(s for s in text.splitlines() if s.startswith("Daily star counts are not collected"))
    assert "repo_trends.stars_30d" in hint


NULL_ON_UNMEASURED_DAYS = """CREATE OR REPLACE VIEW repo_daily_metrics AS
    SELECT COALESCE(s.repo_id, a.repo_id) AS repo_id, COALESCE(s.date, a.date) AS date,
           s.stars_new AS stars_new, s.forks_new AS forks_new, COALESCE(a.pushes, 0) AS pushes,
           COALESCE(a.prs_merged, 0) AS prs_merged, COALESCE(a.releases, 0) AS releases
    FROM repo_stars_daily s FULL OUTER JOIN repo_activity_daily a ON s.repo_id = a.repo_id AND s.date = a.date"""


def with_unmeasured_days(path):
    """A fake snapshot in the form of exports since 2026-12-14: no star snapshots from 09-25 to 10-05, and
    repo_daily_metrics keeps stars_new NULL (not 0) on a day without a measurement."""
    c = duckdb.connect(str(build_fake_db(path)))
    c.execute("DELETE FROM repo_snapshots WHERE CAST(fetched_at AS DATE) BETWEEN DATE '2026-09-25' AND DATE '2026-10-05'")
    c.execute(NULL_ON_UNMEASURED_DAYS)
    return c


def test_describe_names_the_measured_star_days_when_unmeasured_days_are_null(tmp_path):
    # exports since 2026-12-14: stars_new is NULL on every unmeasured day, and the measured days have gaps
    with with_unmeasured_days(tmp_path / "fomo.duckdb") as c:
        gap = c.execute("SELECT sum(stars_new) FROM repo_daily_metrics WHERE date BETWEEN '2026-09-26' AND '2026-10-05'")
        assert gap.fetchone()[0] is None                            # not measured: NULL, not 0
        runs, text = measured_star_days(c), describe(c)
    assert len(runs) == 2 and runs[0][1] < date(2026, 9, 25) and runs[1][0] > date(2026, 10, 5)
    note = next(s for s in text.splitlines() if "are measured only on" in s)
    assert f"{runs[0][0]}..{runs[0][1]}" in note and f"{runs[1][0]}..{runs[1][1]}" in note
    assert "Never COALESCE" in note and "count(stars_new)" in note and "repo_trends.stars_30d" in note
    assert "reads 0 because nothing was measured" not in text and text.count("repo_daily_metrics.forks_new") <= 1


def test_a_star_total_says_which_days_were_measured_whatever_the_planner_wrote(con, tmp_path):
    # What describe() tells the planner is guidance, not a check: a planner can still sum stars_new across
    # unmeasured days, and SUM skips NULLs. The result then carries the measured days in its definition, which
    # the answer step reads and the page shows.
    across = ("SELECT repo_id, sum(stars_new) AS stars, count(stars_new) AS days FROM repo_daily_metrics "
              "WHERE date BETWEEN DATE '2026-09-20' AND DATE '2026-10-10' GROUP BY repo_id ORDER BY stars DESC NULLS LAST")
    unmeasured = "SELECT sum(stars_new) AS stars FROM repo_daily_metrics WHERE date BETWEEN DATE '2026-09-26' AND DATE '2026-10-05'"
    stated = "stars gained = SUM(stars_new), 2026-09-20..2026-10-10"
    prompts = []

    def planner(sql):
        def llm(prompt):
            prompts.append(prompt)
            return json.dumps({"behavior": "answer", "sql": sql, "definition": stated, "message": "", "context_ids": []}
                              if prompt.startswith("TASK: plan") else {"answer": "ok"})
        return llm

    with with_unmeasured_days(tmp_path / "fomo.duckdb") as c:
        runs = measured_star_days(c)
        r = run("Which repos gained the most stars from 2026-09-20 to 2026-10-10?", c, llm=planner(across), today=TODAY)
        assert r.behavior == "answer" and 0 < max(row[2] for row in r.table.rows) < 21     # 21 days asked, fewer summed
        note = star_coverage_note(c, across)
        assert f"{runs[0][0]}..{runs[0][1]}" in note and f"{runs[1][0]}..{runs[1][1]}" in note and "not measured" in note
        assert r.definition == f"{stated} {note}" and f"Definition used: {stated} {note}" in prompts[-1]
        r = run("How many stars from 2026-09-26 to 2026-10-05?", c, llm=planner(unmeasured), today=TODAY)
        assert r.table.rows == [[None]] and "- stars=None" in prompts[-1] and note in r.definition   # never a 0
        r = run("Which repos have the most stars?", c, llm=planner("SELECT repo_name, stars_total FROM repos"), today=TODAY)
        assert r.definition == stated                               # a query that does not read stars_new: no note
        c.execute("DELETE FROM repo_snapshots")                     # no measured day at all
        assert "not measured on any day" in star_coverage_note(c, across)
    assert star_coverage_note(con, across) == ""                    # older exports fill 0: describe() has their note
    with duckdb.connect() as empty:
        assert star_coverage_note(empty, across) == ""              # no such view


def test_star_history_start_without_star_snapshots():
    with duckdb.connect() as empty:
        assert star_history_start(empty) is None                    # no repo_stars_daily table at all
        empty.execute(SCHEMA.read_text())
        assert star_history_start(empty) is None and "only measured from" not in describe(empty)


# ---------- rubric benchmark (Kaijie) ----------

RUBRIC_BENCH = {
    "version": "kaijie-v1", "snapshot_date": "2026-10-14",
    "questions": [
        {"id": "k1", "category": "area_hot", "question": "What's hot in AI agents?", "expected_behavior": "answer",
         "reference_answer": "lightpanda leads.", "must_address": ["names 3 projects", "states the date"],
         "red_flags": ["uses total stars"], "verified_by": []},
        {"id": "k2", "category": "ambiguous", "question": "Conda or the new one?", "expected_behavior": "clarify",
         "reference_answer": "Which new one?", "must_address": ["asks which tool"], "red_flags": [], "verified_by": []},
        {"id": "k3", "category": "unanswerable", "question": "What will be popular next year?",
         "expected_behavior": "refuse", "reference_answer": "Can't predict.", "verified_by": []},
    ]}


def test_rubric_benchmark_scores_behavior_and_judge(con):
    plans = {"What's hot in AI agents?": {"behavior": "answer", "sql": "SELECT 1 AS x", "message": "",
                                           "definition": "", "context_ids": []},
             "Conda or the new one?": {"behavior": "answer", "sql": "SELECT 1 AS x", "message": "",
                                       "definition": "", "context_ids": []},
             "What will be popular next year?": {"behavior": "refuse", "message": "no forecasts", "sql": ""}}
    seen_today = []

    def agent_llm(p):
        if p.startswith("TASK: answer"):
            return json.dumps({"answer": "an answer"})
        seen_today.append("2026-10-15" in p)
        return json.dumps(plans[next(q for q in plans if f"Question: {q}" in p)])

    def judge_llm(p):
        assert p.startswith("TASK: judge") and "an answer" in p
        return json.dumps({"addressed": [True, False], "red_flags": [False], "comment": "ok"})

    assert is_rubric(RUBRIC_BENCH)
    report = evaluate(RUBRIC_BENCH, con, agent="workflow", llm=agent_llm, judge_llm=judge_llm)
    got = {i["id"]: i["result"] for i in report["items"]}
    assert got == {"k1": "correct", "k2": "wrong", "k3": "correct"}
    # k2 answered without stating a definition: still wrong under the lenient score
    assert {i["id"]: i["result_lenient"] for i in report["items"]} == got
    assert all(seen_today)  # as_of 2026-10-14 -> "today" is the day after
    assert report["items"][0]["judge"]["coverage"] == 0.5
    assert report["rubric"]["area_hot"] == {"judged": 1, "failed": 0, "coverage": 0.5, "red_flags": 0, "passed": 0}


def test_gold_agent_is_refused_on_a_rubric_benchmark(con):
    with pytest.raises(ValueError, match="gold-SQL benchmark"):
        evaluate(RUBRIC_BENCH, con, agent="gold")


def test_lenient_score_accepts_a_stated_definition_on_clarify_items(con):
    """Strict: a clarify item needs a question back. Lenient: an answer that states its definition also counts."""
    plan = {"behavior": "answer", "sql": "SELECT 1 AS x", "message": "",
            "definition": "stars gained = SUM(stars_new) over the last 30 days", "context_ids": []}

    def agent_llm(p):
        return json.dumps({"answer": "an answer"}) if p.startswith("TASK: answer") else json.dumps(plan)

    bench = {**RUBRIC_BENCH, "questions": [RUBRIC_BENCH["questions"][1]]}
    item = evaluate(bench, con, agent="workflow", llm=agent_llm)["items"][0]
    assert item["result"] == "wrong" and item["result_lenient"] == "correct"
    assert item["definition"].startswith("stars gained")
