"""Workflow, memory and retrieval tests with scripted LLMs. No network or credentials."""
import json
import re
import threading
from datetime import date
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from agent.contracts import AgentResponse
from agent.evaluate import evaluate, fill_expected, over_refusal
from agent.llm import get_llm
from agent.memory import SessionMemory, Turn
from agent.retrieval import FakeRetriever, HttpRetriever
from agent.workflow import parse_json, run

TODAY = date(2026, 10, 15)
RUST_STARS = "SELECT repo_name, stars_total FROM repos WHERE domain = 'rust-database' ORDER BY stars_total DESC"


class ScriptedLLM:
    """Replies with the queued answers in order and records every prompt."""

    def __init__(self, *replies):
        self.replies, self.prompts = list(replies), []

    def __call__(self, prompt):
        self.prompts.append(prompt)
        r = self.replies.pop(0)
        return r if isinstance(r, str) else json.dumps(r)


def plan(behavior="answer", sql="", message="", definition="", context_ids=()):
    return {"behavior": behavior, "sql": sql, "message": message, "definition": definition,
            "context_ids": list(context_ids)}


# ---------- workflow ----------

def test_sql_answer_returns_table_definition_and_answer(con):
    llm = ScriptedLLM(plan(sql=RUST_STARS, definition="stars_total at snapshot"), {"answer": "surrealdb leads"})
    r = run("Which Rust databases have the most stars?", con, llm=llm, today=TODAY)
    assert r.behavior == "answer" and r.answer == "surrealdb leads" and r.error is None
    assert r.table.columns == ["repo_name", "stars_total"] and len(r.table.rows) == 4
    assert r.sql == RUST_STARS and r.definition == "stars_total at snapshot"
    assert r.data_window.start == "2026-04-01" and r.data_window.end == "2026-10-14"
    assert r.trace.llm_calls == 2 and r.trace.sql_attempts == 1
    assert "repo_daily_metrics" in llm.prompts[0] and "2026-10-15" in llm.prompts[0]
    assert "repo_name=old/deaddb" in llm.prompts[1]  # the answer step sees the rows
    AgentResponse.model_validate_json(r.model_dump_json())  # JSON round trip for the API


def test_answer_llm_writes_only_the_answer(con):
    llm, answer_llm = ScriptedLLM(plan(sql=RUST_STARS)), ScriptedLLM({"answer": "from the tuned model"})
    r = run("Which Rust databases have the most stars?", con, llm=llm, answer_llm=answer_llm, today=TODAY)
    assert r.answer == "from the tuned model" and r.trace.llm_calls == 2
    assert len(llm.prompts) == 1 and "repo_name=old/deaddb" in answer_llm.prompts[0]


def test_answer_from_retrieved_context_without_sql(con):
    llm = ScriptedLLM(plan(context_ids=["readme:astral-sh/uv"]), {"answer": "uv is a fast package manager"})
    r = run("What is uv?", con, llm=llm, retriever=FakeRetriever(), today=TODAY)
    assert r.behavior == "answer" and r.table is None and r.sql == ""
    assert [c.id for c in r.sources] == ["readme:astral-sh/uv"]
    assert "readme:astral-sh/uv" in r.trace.retrieved_ids
    assert "[readme:astral-sh/uv]" in llm.prompts[0]  # context reached the plan prompt


def test_plan_prompt_answers_from_documents_before_refusing(con):
    llm = ScriptedLLM(plan("refuse", message="no data"), plan("refuse", message="no data"))
    run("Did SurrealDB change its license?", con, llm=llm, retriever=FakeRetriever(), today=TODAY)
    prompt = llm.prompts[0]
    assert "what a release changed" in prompt and "release notes or a README" in prompt
    assert "only when neither a SQL query over the views nor the retrieved context" in prompt
    assert 'use "partial", not "refuse"' in prompt
    assert 'closer thing the views can show, that is not a refusal: answer it as "partial"' in prompt
    assert 'When the data has a standard definition for what is asked, answer\n  with it ("answer", not "partial")' in prompt


def test_a_refusal_with_the_named_project_in_context_is_asked_once_more(con):
    llm = ScriptedLLM(plan("refuse", message="licenses are not tracked"),
                      plan("partial", message="no license history", context_ids=["readme:surrealdb/surrealdb"]),
                      {"answer": "From the README: ..."})
    r = run("Did SurrealDB change its license?", con, llm=llm, retriever=FakeRetriever(), today=TODAY)
    assert r.behavior == "partial" and r.error is None and r.answer == "From the README: ..."
    assert [c.id for c in r.sources] == ["readme:surrealdb/surrealdb"]
    assert r.trace.llm_calls == 3 and "recheck" in r.trace.steps_ms
    assert 'You chose "refuse"' in llm.prompts[1] and "documents of the project(s)" in llm.prompts[1]
    assert "readme:surrealdb/surrealdb" in llm.prompts[1].split("You chose")[1]
    assert "licenses are not tracked" in llm.prompts[1]   # its previous reason


def test_a_failed_recheck_keeps_the_refusal(con):
    llm = ScriptedLLM(plan("refuse", message="licenses are not tracked"), "not json")
    r = run("Did SurrealDB change its license?", con, llm=llm, retriever=FakeRetriever(), today=TODAY)
    assert r.behavior == "refuse" and r.answer == "licenses are not tracked" and r.error is None


def test_a_refusal_without_the_named_project_in_context_stands(con):
    llm = ScriptedLLM(plan("refuse", message="a prediction"))
    r = run("Which project will be hot next year?", con, llm=llm, retriever=FakeRetriever(), today=TODAY)
    assert r.behavior == "refuse" and r.trace.llm_calls == 1


def test_partial_answer_from_retrieved_context_without_sql(con):
    llm = ScriptedLLM(plan("partial", message="the data has no license history",
                           context_ids=["readme:surrealdb/surrealdb"]),
                      {"answer": "The README describes SurrealDB; its license history is not in the data."})
    r = run("Is SurrealDB still under the BSL?", con, llm=llm, retriever=FakeRetriever(), today=TODAY)
    assert r.behavior == "partial" and r.error is None and r.table is None and r.sql == ""
    assert [c.id for c in r.sources] == ["readme:surrealdb/surrealdb"]
    assert "[readme:surrealdb/surrealdb]" in llm.prompts[1]  # the answer step sees the cited document
    assert "the data has no license history" in llm.prompts[1]  # and what the answer cannot tell


@pytest.mark.parametrize("behavior", ["clarify", "refuse"])
def test_clarify_and_refuse_skip_sql(con, behavior):
    llm = ScriptedLLM(plan(behavior, message="Do you mean stars or downloads?"))
    r = run("What's the most popular package manager?", con, llm=llm, today=TODAY)
    assert r.behavior == behavior and r.answer == "Do you mean stars or downloads?"
    assert r.table is None and r.trace.llm_calls == 1


def test_failed_sql_is_retried_once_with_the_error(con):
    llm = ScriptedLLM(plan(sql="SELECT nope FROM repos"), plan(sql=RUST_STARS), {"answer": "ok"})
    r = run("Which Rust databases have the most stars?", con, llm=llm, today=TODAY)
    assert r.behavior == "answer" and r.trace.sql_attempts == 2 and r.sql == RUST_STARS
    assert "previous SQL failed" in llm.prompts[1] and "nope" in llm.prompts[1]


def test_unsafe_sql_twice_is_an_error_not_a_crash(con):
    llm = ScriptedLLM(plan(sql="DROP TABLE repos"), plan(sql="DROP TABLE repos"))
    r = run("Delete everything", con, llm=llm, today=TODAY)
    assert r.behavior == "error" and "UnsafeSQL" in r.error and r.answer


@pytest.mark.parametrize("reply", ["not json", json.dumps({"behavior": "dance"})])
def test_bad_llm_reply_is_an_error(con, reply):
    r = run("Anything?", con, llm=ScriptedLLM(reply), today=TODAY)
    assert r.behavior == "error" and r.error


def test_llm_exception_is_an_error(con):
    def broken(_prompt):
        raise RuntimeError("GCP_PROJECT is not set")
    r = run("Anything?", con, llm=broken, today=TODAY)
    assert r.behavior == "error" and "GCP_PROJECT" in r.error


def test_failed_answer_step_writes_out_the_result(con):
    llm = ScriptedLLM(plan(sql=RUST_STARS, definition="stars_total at snapshot"), "garbage")
    r = run("Which Rust databases have the most stars?", con, llm=llm, today=TODAY)
    assert r.behavior == "answer" and len(r.table.rows) == 4 and r.error is None
    assert r.trace.answer_error == "no valid JSON from the LLM"
    assert r.answer.startswith("The written answer could not be generated this time, so here is the query result "
                               "(stars_total at snapshot): 1. repo_name old/deaddb, stars_total 13,784; 2. ")


def test_answer_call_exception_is_kept_in_the_trace(con):
    def llm(prompt):
        if prompt.startswith("TASK: answer"):
            raise TimeoutError("The read operation timed out")
        return json.dumps(plan(sql=RUST_STARS))
    r = run("Which Rust databases have the most stars?", con, llm=llm, today=TODAY)
    assert r.behavior == "answer" and r.error is None and "13,784" in r.answer
    assert r.trace.answer_error == "LLM call failed: TimeoutError: The read operation timed out"


def test_retriever_failure_does_not_stop_the_answer(con):
    class Down:
        name = "down"

        def retrieve(self, query, k=5):
            raise ConnectionError("rag service down")
    llm = ScriptedLLM(plan(sql=RUST_STARS), {"answer": "ok"})
    r = run("Which Rust databases have the most stars?", con, llm=llm, retriever=Down(), today=TODAY)
    assert r.behavior == "answer" and "rag service down" in r.trace.retrieval_error


@pytest.mark.parametrize("raw", ['```json\n{"a": 1}\n```', 'Sure! {"a": 1}', '{"a": 1}'])
def test_parse_json_tolerates_fences_and_chatter(raw):
    assert parse_json(raw) == {"a": 1}


# ---------- memory ----------

def test_memory_carries_the_conversation(con):
    mem = SessionMemory()
    llm = ScriptedLLM(plan("clarify", message="Stars or downloads?"),
                      plan(sql=RUST_STARS, definition="GitHub stars"), {"answer": "ok"})
    r1 = run("What's the most popular Rust database?", con, llm=llm, memory=mem, today=TODAY)
    r2 = run("GitHub stars", con, llm=llm, memory=mem, session_id=r1.session_id, today=TODAY)
    assert r2.session_id == r1.session_id and r2.behavior == "answer"
    assert "User: What's the most popular Rust database?" in llm.prompts[1]
    assert "Assistant (clarify): Stars or downloads?" in llm.prompts[1]
    assert [t.question for t in mem.get(r1.session_id)] == ["What's the most popular Rust database?", "GitHub stars"]


def test_memory_keeps_only_recent_turns_and_sessions():
    mem = SessionMemory(max_turns=2, max_sessions=2)
    for i in range(3):
        mem.add("a", Turn(f"q{i}", "answer", "x"))
    assert [t.question for t in mem.get("a")] == ["q1", "q2"]
    mem.add("b", Turn("q", "answer", "x"))
    mem.add("c", Turn("q", "answer", "x"))  # "a" is least recently used -> dropped
    assert mem.get("a") == [] and mem.clear("b") and not mem.clear("b")


def test_errors_are_not_remembered(con):
    mem = SessionMemory()
    r = run("Anything?", con, llm=ScriptedLLM("not json"), memory=mem, today=TODAY)
    assert mem.get(r.session_id) == []


# ---------- retrieval ----------

def test_fake_retriever_ranks_matching_chunk_first():
    hits = FakeRetriever().retrieve("What is uv?", k=3)
    assert hits[0].repo == "astral-sh/uv" and hits[0].score > 0 and len(hits) <= 3


def test_http_retriever_speaks_the_contract():
    seen = {}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            seen["path"] = self.path
            seen["body"] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            body = json.dumps({"chunks": [{"id": "c1", "text": "hello", "source": "docs", "score": 0.9}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        chunks = HttpRetriever(f"http://127.0.0.1:{server.server_port}/").retrieve("uv stars", k=2)
    finally:
        server.shutdown()
    assert seen == {"path": "/retrieve", "body": {"query": "uv stars", "k": 2}}
    assert chunks[0].id == "c1" and chunks[0].score == 0.9


# ---------- offline fake LLM ----------

@pytest.mark.parametrize("question, behavior", [
    ("Which repos have the most stars?", "answer"),
    ("What is uv?", "answer"),
    ("What's the most popular package manager?", "clarify"),
    ("How many companies use uv in production?", "refuse"),
])
def test_fake_llm_covers_every_behavior(con, question, behavior):
    r = run(question, con, llm=get_llm("fake"), retriever=FakeRetriever(), today=TODAY)
    assert r.behavior == behavior and r.answer.startswith("[fake LLM]")


# ---------- evaluation ----------

def test_workflow_agent_scores_100_with_an_oracle_llm(con, bench):
    fill_expected(bench, con, overwrite=True)
    by_question = {q["question"]: q for q in bench["questions"]}

    def oracle(prompt):
        if prompt.startswith("TASK: answer"):
            return json.dumps({"answer": "see table"})
        q = by_question[re.search(r"^Question: (.*)$", prompt, re.M).group(1)]
        if q["expected_behavior"] != "answer":
            return json.dumps(plan(q["expected_behavior"], message="m"))
        return json.dumps(plan(sql=q["gold_sql"]))

    report = evaluate(bench, con, agent="workflow", llm=oracle)
    wrong = [i for i in report["items"] if i["result"] != "correct"]
    assert not wrong, wrong
    assert report["over_refusal"]["refused"] == 0 and report["over_refusal"]["answerable"] > 0


def test_over_refusal_counts_refused_answerable_questions():
    items = [{"id": "a", "expected": "answer", "got": "refuse"}, {"id": "b", "expected": "partial", "got": "partial"},
             {"id": "c", "expected": "refuse", "got": "refuse"}, {"id": "d", "expected": "answer", "got": "error"}]
    assert over_refusal(items) == {"answerable": 2, "refused": 1, "rate": 0.5, "ids": ["a"]}
    assert over_refusal([])["rate"] is None


# ---------- latency breakdown ----------

def test_steps_ms_records_each_step(con):
    llm = ScriptedLLM(plan(sql="SELECT nope FROM repos"), plan(sql=RUST_STARS), {"answer": "ok"})
    r = run("Which Rust databases have the most stars?", con, llm=llm, retriever=FakeRetriever(), today=TODAY)
    assert set(r.trace.steps_ms) == {"retrieve", "schema", "plan", "query", "retry", "answer"}
    assert sum(r.trace.steps_ms.values()) <= r.trace.latency_ms + len(r.trace.steps_ms)
