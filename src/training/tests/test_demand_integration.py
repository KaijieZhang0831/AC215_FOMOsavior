"""Integration: the agent API (fake model, synthetic database) writes its log, and the demand report and the page
read it back. Covers POST /ask and POST /feedback through FastAPI, the JSON log line as Cloud Logging stores it,
and the report's join of feedback to its question. No model, no network."""
import json
import logging
from datetime import datetime, timezone
from pathlib import Path

import pytest

pytest.importorskip("httpx")                      # FastAPI's TestClient
from fastapi.testclient import TestClient          # noqa: E402

from agent import logs                             # noqa: E402
from agent.api import create_app                   # noqa: E402
from agent.fakes import build_fake_db              # noqa: E402
from agent.llm import get_llm                      # noqa: E402
from agent.retrieval import FakeRetriever          # noqa: E402
from training import demand                        # noqa: E402

SCHEMA = Path(__file__).resolve().parents[3] / "src" / "corpus" / "corpus" / "metrics_schema.sql"
QUESTION = "Which Rust database projects gained the most stars in the past 30 days?"


def exported(records) -> str:
    """The log lines as a Cloud Logging export holds them: the JSON line under jsonPayload, with a timestamp."""
    lines = []
    for r in records:
        payload = json.loads(logs.JsonFormatter().format(r))
        stamp = datetime.fromtimestamp(r.created, tz=timezone.utc).isoformat().replace("+00:00", "Z")
        lines.append(json.dumps({"timestamp": stamp, "severity": payload["severity"], "jsonPayload": payload}))
    return "\n".join(lines) + "\n"


def app(tmp_path):
    db = build_fake_db(tmp_path / "fomo.duckdb", schema=SCHEMA)
    return TestClient(create_app(db_path=db, llm=get_llm("fake"), retriever=FakeRetriever()))


def test_ask_and_feedback_flow_into_the_report_and_the_page(tmp_path, caplog, monkeypatch, capsys):
    monkeypatch.setenv("FOMO_DEMAND_LOG", "1")
    client = app(tmp_path)
    with caplog.at_level(logging.INFO, logger="agent.api"):
        answer = client.post("/ask", json={"question": QUESTION}).json()
        sent = client.post("/feedback", json={"session_id": answer["session_id"], "helpful": False,
                                              "comment": "Wanted downloads too, mail a@b.co"})
    assert sent.json() == {"ok": True, "recorded": True}
    log = tmp_path / "export.jsonl"
    log.write_text(exported([r for r in caplog.records if r.name == "agent.api"]))
    raw = log.read_text()
    assert QUESTION not in raw and "a@b.co" not in raw                 # never the question, never an address

    (question,) = demand.read_entries(log)
    assert {"rust", "database"} <= set(question["keywords"]) and question["session_id"] == answer["session_id"]
    notes = demand.feedback_summary(demand.read_entries(log), demand.read_entries(log, "feedback"), min_count=1)
    assert notes["rated"] == 1 and notes["unhelpful"] == 1 and notes["unmatched"] == 0
    assert notes["comments"][0]["comment"] == "Wanted downloads too, mail [address]"

    page = tmp_path / "trends.html"
    assert demand.main(["report", str(log), "--html", str(page)]) == 0
    assert "1 answers rated, 1 not helpful" in capsys.readouterr().out
    html = page.read_text()
    assert "database" in html and QUESTION not in html and "Wanted downloads" not in html   # no feedback on the page
    assert '"sample":false' in html


def test_with_demand_logging_off_the_report_has_nothing_to_show(tmp_path, caplog, monkeypatch, capsys):
    monkeypatch.delenv("FOMO_DEMAND_LOG", raising=False)
    client = app(tmp_path)
    with caplog.at_level(logging.INFO, logger="agent.api"):
        answer = client.post("/ask", json={"question": QUESTION}).json()
        assert client.post("/feedback", json={"session_id": answer["session_id"], "helpful": True}).json()["recorded"] is False
    log = tmp_path / "export.jsonl"
    log.write_text(exported([r for r in caplog.records if r.name == "agent.api"]))
    (question,) = demand.read_entries(log)
    assert question["keywords"] == [] and demand.read_entries(log, "feedback") == []
    assert demand.main(["report", str(log)]) == 0
    assert "answers rated" not in capsys.readouterr().out
