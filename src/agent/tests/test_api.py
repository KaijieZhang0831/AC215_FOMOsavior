"""HTTP API tests (FastAPI TestClient) and the sample responses the frontend builds against."""
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from agent.api import create_app
from agent.contracts import AgentResponse
from agent.llm import get_llm
from agent.retrieval import FakeRetriever

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


@pytest.fixture
def client(db_path):
    return TestClient(create_app(db_path=db_path, llm=get_llm("fake"), retriever=FakeRetriever()))


def test_ask_returns_an_agent_response(client):
    r = client.post("/ask", json={"question": "Which repos have the most stars?"})
    assert r.status_code == 200
    body = AgentResponse.model_validate(r.json())
    assert body.behavior == "answer" and body.table.rows and body.session_id


def test_session_id_keeps_the_conversation(client):
    first = client.post("/ask", json={"question": "What's the most popular package manager?"}).json()
    assert first["behavior"] == "clarify"
    # the fake LLM only stops clarifying once the conversation has history
    second = client.post("/ask", json={"question": "What's the most popular package manager?",
                                       "session_id": first["session_id"]}).json()
    assert second["behavior"] == "answer" and second["session_id"] == first["session_id"]
    assert client.delete(f"/sessions/{first['session_id']}").json() == {"cleared": True}


def test_missing_database_is_an_error_response(tmp_path):
    client = TestClient(create_app(db_path=tmp_path / "missing.duckdb", llm=get_llm("fake")))
    r = client.post("/ask", json={"question": "anything"})
    assert r.status_code == 200 and r.json()["behavior"] == "error"


def test_empty_question_is_rejected(client):
    assert client.post("/ask", json={"question": ""}).status_code == 422


def test_health_and_cors(client):
    h = client.get("/health").json()
    assert h["status"] == "ok" and h["retriever"] == "fake" and h["db_exists"]
    r = client.options("/ask", headers={"Origin": "http://localhost:3000", "Access-Control-Request-Method": "POST"})
    assert r.headers.get("access-control-allow-origin") in ("*", "http://localhost:3000")


@pytest.mark.parametrize("path", sorted(EXAMPLES.glob("*.json")), ids=lambda p: p.name)
def test_examples_match_the_contract(path):
    AgentResponse.model_validate(json.loads(path.read_text()))


def test_there_is_an_example_per_behavior():
    behaviors = {json.loads(p.read_text())["behavior"] for p in EXAMPLES.glob("*.json")}
    assert behaviors >= {"answer", "clarify", "refuse", "error"}
