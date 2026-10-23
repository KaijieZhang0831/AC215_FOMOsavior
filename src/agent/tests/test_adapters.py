"""Adapters to the other services, using the formats their code produces today:

  src/rag     rag.retrieve.retrieve(query, top_k) -> [{text, source, section, distance}]
  src/corpus  data/docs.jsonl (publish.py), data/hot.json, config/areas.yaml
  rubric benchmarks (benchmark/record/questions_ms2_kaijie.json)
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
from agent.schema_context import data_window, describe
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
    (tmp_path / "hot.json").write_text(json.dumps(hot))
    (tmp_path / "areas.yaml").write_text(
        "areas:\n"
        "  llm-agents:\n    description: AI agents and agent frameworks - tool use, multi-agent systems\n"
        "    topics: [ai-agents]\n"
        "  python-tooling:\n    description: Python packaging, linting and type checking\n    topics: [python]\n")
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

def test_hot_question_gets_the_area_hot_list_first(corpus_dir):
    r = CorpusRetriever(corpus_dir, corpus_dir / "areas.yaml")
    hits = r.retrieve("Are there any good open-source agent projects right now?", k=3)
    assert hits[0].id == "hot:llm-agents"
    assert "1. lightpanda-io/browser - Headless browser for AI agents (16800 stars in the last 30 days" in hits[0].text
    assert "star burst" in hits[0].text and "as of 2026-10-16 07:29:03" in hits[0].text
    assert "AI agents and agent frameworks" in hits[0].text  # area description from areas.yaml


def test_project_question_gets_its_documents(corpus_dir):
    hits = CorpusRetriever(corpus_dir, corpus_dir / "areas.yaml").retrieve("What is uv?", k=2)
    assert hits[0].id == "gh_readme:1"


def test_corpus_retriever_from_env(corpus_dir, monkeypatch):
    monkeypatch.setenv("FOMO_RETRIEVER", "corpus")
    monkeypatch.setenv("FOMO_CORPUS_DIR", str(corpus_dir))
    monkeypatch.setenv("FOMO_AREAS", str(corpus_dir / "missing.yaml"))  # descriptions are optional
    assert get_retriever().name == "corpus"


def test_corpus_retriever_says_what_is_missing(tmp_path):
    with pytest.raises(FileNotFoundError, match="corpus daemon"):
        CorpusRetriever(tmp_path)


def test_hot_list_answer_through_the_workflow(con, corpus_dir):
    replies = iter([{"behavior": "answer", "sql": "", "message": "", "context_ids": ["hot:llm-agents"],
                     "definition": "hot list as of 2026-10-16"}, {"answer": "lightpanda leads"}])
    prompts = []

    def llm(p):
        prompts.append(p)
        return json.dumps(next(replies))
    r = run("What's hot in AI agents?", con, llm=llm, retriever=CorpusRetriever(corpus_dir), today=TODAY)
    assert r.behavior == "answer" and r.table is None and r.sources[0].id == "hot:llm-agents"
    assert "lightpanda-io/browser" in prompts[1]  # the answer step sees the hot list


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


def test_describe_lists_domains_from_the_data(con):
    assert "Domains in the database (repos.domain): python-packaging, rust-database." in describe(con)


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
    assert all(seen_today)  # as_of 2026-10-14 -> "today" is the day after
    assert report["items"][0]["judge"]["coverage"] == 0.5
    assert report["rubric"]["area_hot"] == {"judged": 1, "coverage": 0.5, "red_flags": 0}


def test_gold_agent_is_refused_on_a_rubric_benchmark(con):
    with pytest.raises(ValueError, match="gold-SQL benchmark"):
        evaluate(RUBRIC_BENCH, con, agent="gold")
