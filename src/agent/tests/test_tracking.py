"""Benchmark scores for W&B and the frozen test split; offline, W&B itself is not imported."""
import json

from agent.evaluate import select_split
from agent.tracking import summarize


def test_summarize_reports_accuracy_by_behaviour_and_category():
    report = {"items": [
        {"id": "a", "category": "hot", "expected": "answer", "got": "answer", "result": "correct"},
        {"id": "b", "category": "hot", "expected": "answer", "got": "refuse", "result": "wrong"},
        {"id": "c", "category": "limits", "expected": "refuse", "got": "refuse", "result": "correct"},
        {"id": "d", "category": "limits", "expected": "answer", "got": "answer", "result": "unlabeled"},
    ], "skipped": [{"id": "e"}],
        "rubric": {"hot": {"judged": 2, "coverage": 0.5, "red_flags": 1}, "limits": {"judged": 1, "coverage": 1.0, "red_flags": 0}}}
    s = summarize(report)
    assert s["accuracy"] == round(2 / 3, 4) and s["n_unlabeled"] == 1 and s["n_skipped"] == 1
    assert s["accuracy/behaviour/answer"] == 0.5 and s["accuracy/behaviour/refuse"] == 1.0
    assert s["accuracy/category/limits"] == 1.0
    assert s["rubric/coverage"] == round(2 / 3, 4) and s["rubric/red_flags"] == 1


def test_select_split_keeps_only_that_split(tmp_path):
    f = tmp_path / "split.json"
    f.write_text(json.dumps({"assignments": {"q1": "test", "q2": "train"}}))
    bench = {"version": "v", "questions": [{"id": "q1"}, {"id": "q2"}, {"id": "q3"}]}
    assert [q["id"] for q in select_split(bench, f, "test")["questions"]] == ["q1"]
    assert select_split(bench, f, "test")["version"] == "v"


def test_run_names_tell_the_answer_models_apart():
    from agent.tracking import answer_tag
    assert answer_tag(None) == "" and answer_tag("") == ""
    assert answer_tag("gemini-3.8-flash") == "-answer-gemini-3.8-flash"     # as deployed
    assert answer_tag("gemini-2.5-flash") == "-answer-gemini-2.5-flash"     # untuned base
    assert answer_tag("projects/1/locations/us-central1/endpoints/456") == "-answer-endpoint-456"   # tuned


def test_failed_judgments_and_agent_errors_are_counted_not_dropped():
    from agent.rubric import summarize as rubric_summary
    items = [{"category": "hot", "got": "answer", "judge": {"coverage": 0.5, "red_flags_hit": 0}},
             {"category": "hot", "got": "error", "judge": {"error": "ClientError: 403"}},
             {"category": "limits", "got": "error", "judge": {"error": "judge did not return JSON"}}]
    r = rubric_summary(items)
    assert r["hot"] == {"judged": 1, "failed": 1, "coverage": 0.5, "red_flags": 0, "passed": 0}
    assert r["limits"]["coverage"] is None and r["limits"]["failed"] == 1
    report = {"items": [{**it, "id": str(i), "expected": "answer", "result": "wrong"} for i, it in enumerate(items)],
              "rubric": r}
    s = summarize(report)
    assert s["rubric/judge_failed"] == 2 and s["n_agent_errors"] == 2 and s["rubric/coverage"] == 0.5
