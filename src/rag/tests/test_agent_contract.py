"""Contract test with the agent: its real retrievers (src/agent/agent/retrieval.py) against this package.

The agent reaches the vector store in two ways: over HTTP (FOMO_RETRIEVER=http, HttpRetriever
posting to /retrieve) and in process (FOMO_RETRIEVER=rag, RagRetriever calling retrieve()). Both
map what they get onto the agent's Chunk with to_chunk(). These tests run the service on a real
local port and call it with the agent's own client, so renaming a field on either side fails
here instead of silently dropping titles and links from the agent's citations.

Skipped when src/agent is not next to src/rag (for example in the rag Docker image).
"""
import threading
import time
from pathlib import Path

import pytest
import uvicorn

from rag.api import create_app

AGENT_PROJECT = Path(__file__).resolve().parents[2] / "agent"
QUESTION = "Which cloud models can Ollama run in v0.40.5?"


@pytest.fixture
def agent_retrieval(monkeypatch):
    if not (AGENT_PROJECT / "agent" / "retrieval.py").is_file():
        pytest.skip("src/agent is not available next to src/rag")
    monkeypatch.syspath_prepend(str(AGENT_PROJECT))
    return pytest.importorskip("agent.retrieval")


@pytest.fixture
def service_url(indexed):
    """The retrieval service on a free local port, over the sample index."""
    server = uvicorn.Server(uvicorn.Config(create_app(), host="127.0.0.1", port=0, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.02)
    assert server.started, "the service did not start"
    port = server.servers[0].sockets[0].getsockname()[1]
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(timeout=5)


def test_the_agents_http_retriever_gets_citable_chunks(agent_retrieval, service_url):
    chunks = agent_retrieval.HttpRetriever(service_url).retrieve(QUESTION, k=3)
    assert len(chunks) == 3
    first = chunks[0]
    assert "clef:cloud" in first.text
    assert (first.source, first.repo, first.url) == ("release_note", "ollama/ollama", "https://github.com/ollama/ollama")
    assert first.title == "ollama/ollama v0.40.5 > What's Changed"
    assert first.id.startswith("gh_release:2:") and 0 < first.score <= 1          # score = 1 - cosine distance
    assert first.metadata["origin"] == "github" and first.metadata["section"] == "What's Changed"
    assert [c.score for c in chunks] == sorted((c.score for c in chunks), reverse=True)


def test_service_and_in_process_retrievers_agree(agent_retrieval, service_url):
    over_http = agent_retrieval.HttpRetriever(service_url).retrieve(QUESTION, k=5)
    in_process = agent_retrieval.RagRetriever().retrieve(QUESTION, k=5)
    assert [c.model_dump() for c in over_http] == [c.model_dump() for c in in_process]


def test_a_stopped_service_is_an_error_the_agent_can_catch(agent_retrieval):
    # workflow.run() turns a retriever exception into trace.retrieval_error and answers without context
    with pytest.raises(OSError):
        agent_retrieval.HttpRetriever("http://127.0.0.1:9", timeout=2).retrieve(QUESTION)
