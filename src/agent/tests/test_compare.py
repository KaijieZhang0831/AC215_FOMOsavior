"""compare.py with the fake LLM: report shape and the latency table, no credentials."""
from datetime import date

from agent import compare, sqlguard


def test_compare_report_and_latency_table(db_path, monkeypatch):
    monkeypatch.setenv("FOMO_LLM", "fake")
    monkeypatch.setattr(sqlguard, "DB_PATH", db_path)
    monkeypatch.setitem(compare.PLAIN, "gemini", lambda prompt: "plain: " + prompt)
    report = compare.run_compare(["Which repos have the most stars?", "How many companies use uv in production?"],
                                 ["gemini"], date(2026, 10, 15))
    first, second = report["items"]
    assert first["agent"]["behavior"] == "answer" and first["agent"]["rows"]
    assert {"schema", "plan", "query", "answer"} <= set(first["agent"]["steps_ms"])
    assert second["agent"]["behavior"] == "refuse"
    assert first["plain"]["gemini"]["answer"] == "plain: Today is 2026-10-15. Which repos have the most stars?"
    table = compare.latency_table(report)
    assert table.splitlines()[0].startswith("| question | total | retrieve | schema | plan |")
    assert "| **mean** |" in table
    assert "## Which repos have the most stars?" in compare.markdown(report)
