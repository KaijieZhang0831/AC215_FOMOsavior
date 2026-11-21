"""retrieval_eval: Hit@k, recall and MRR of a retriever on the questions that name evidence documents."""
import json

import pytest

from agent.contracts import Chunk
from agent.retrieval import to_chunk
from agent.retrieval_eval import compare, evaluate, load_questions, percentile, ranked_documents, score, summarize


def doc(doc_id: str) -> Chunk:
    return Chunk(id=doc_id, text="t", source="readme")


def part(doc_id: str, section: str) -> Chunk:
    return to_chunk({"text": f"{section} of {doc_id}", "source": "github", "section": section, "distance": 0.2,
                     "doc_id": doc_id})


class Fixed:
    """Returns the same results for a question; raises for questions listed in `fail`."""

    def __init__(self, name: str, results: dict[str, list[Chunk]], fail: tuple[str, ...] = ()):
        self.name, self.results, self.fail, self.last_error = name, results, fail, None

    def retrieve(self, query: str, k: int = 5) -> list[Chunk]:
        if query in self.fail:
            raise OSError("down")
        return self.results.get(query, [])[:k]


QUESTIONS = [
    {"id": "q1", "category": "what_is", "question": "one", "evidence_docs": ["a"]},
    {"id": "q2", "category": "release_content", "question": "two", "evidence_docs": ["b", "c"]},
    {"id": "q3", "category": "release_content", "question": "three", "evidence_docs": ["d"]},
]


def test_only_questions_with_evidence_documents_are_loaded(tmp_path):
    path = tmp_path / "bench.json"
    path.write_text(json.dumps({"questions": [{"id": "x", "evidence_docs": []}, {"id": "y", "evidence_docs": ["a"]},
                                              {"id": "z"}]}))
    assert [q["id"] for q in load_questions(path)] == ["y"]


def test_the_benchmark_file_has_the_documented_number_of_evidence_questions():
    assert len(load_questions("../../benchmark/questions/questions_ms3.json")) == 131


def test_chunks_of_one_document_count_once():
    assert ranked_documents([part("a", "Intro"), part("a", "Usage"), doc("b"), part("a", "API")]) == ["a", "b"]


@pytest.mark.parametrize("retrieved, evidence, expected", [
    (["a", "x"], ["a"], {"hit": 1, "recall": 1.0, "rr": 1.0}),
    (["x", "y", "a"], ["a"], {"hit": 1, "recall": 1.0, "rr": 1 / 3}),
    (["x", "b"], ["b", "c"], {"hit": 1, "recall": 0.5, "rr": 0.5}),
    (["x", "y"], ["a"], {"hit": 0, "recall": 0.0, "rr": 0.0}),
    ([], ["a"], {"hit": 0, "recall": 0.0, "rr": 0.0}),
], ids=["first", "third", "one of two", "miss", "nothing retrieved"])
def test_score(retrieved, evidence, expected):
    assert score(retrieved, evidence) == pytest.approx(expected)


def test_percentile_is_nearest_rank():
    assert percentile([], 95) == 0.0
    assert percentile([5.0], 95) == 5.0
    assert percentile(list(range(1, 101)), 95) == 95 and percentile(list(range(1, 101)), 50) == 50


def test_evaluate_scores_every_question_and_groups_by_category():
    r = Fixed("demo", {"one": [doc("a")], "two": [doc("x"), part("c", "A")], "three": [doc("x")]})
    ticks = iter(range(100))
    report = evaluate(r, QUESTIONS, k=5, clock=lambda: next(ticks) * 0.010)
    assert (report["retriever"], report["k"]) == ("demo", 5)
    assert report["summary"] == {"n": 3, "hit_at_k": 0.6667, "recall_at_k": 0.5, "mrr": 0.5, "latency_ms_mean": 10,
                                 "latency_ms_p95": 10, "errors": 0, "degraded": 0}
    assert report["by_category"]["what_is"]["hit_at_k"] == 1.0
    assert report["by_category"]["release_content"]["n"] == 2 and report["by_category"]["release_content"]["hit_at_k"] == 0.5
    assert report["items"][1]["retrieved"] == ["x", "c"] and report["items"][1]["evidence"] == ["b", "c"]


def test_k_is_passed_to_the_retriever():
    r = Fixed("demo", {"one": [doc("x"), doc("y"), doc("a")]})
    assert evaluate(r, QUESTIONS[:1], k=2)["summary"]["hit_at_k"] == 0.0
    assert evaluate(r, QUESTIONS[:1], k=3)["summary"]["hit_at_k"] == 1.0


def test_a_failing_question_scores_zero_and_is_counted():
    r = Fixed("demo", {"one": [doc("a")]}, fail=("two",))
    report = evaluate(r, QUESTIONS[:2])
    assert report["summary"]["errors"] == 1 and report["summary"]["hit_at_k"] == 0.5
    assert report["items"][1]["error"] == "OSError: down"


def test_degraded_answers_are_counted():
    r = Fixed("hybrid", {"one": [doc("a")]})
    r.last_error = "http: OSError: down"
    assert evaluate(r, QUESTIONS[:1])["summary"]["degraded"] == 1


def test_summarize_of_nothing_is_zeros():
    assert summarize([])["n"] == 0 and summarize([])["hit_at_k"] == 0.0


def test_compare_lists_what_each_retriever_gains_and_loses_against_the_first():
    base = evaluate(Fixed("corpus", {"one": [doc("a")], "two": [doc("x")]}), QUESTIONS[:2])
    other = evaluate(Fixed("hybrid", {"one": [doc("x")], "two": [doc("b")]}), QUESTIONS[:2])
    table = compare([base, other])
    assert "| corpus | 2 | 0.500 |" in table and "| hybrid | 2 | 0.500 |" in table
    assert "hybrid vs corpus: finds 1 questions it misses, misses 1 it finds." in table


def test_cached_asks_the_retriever_once_per_query_and_k():
    from agent.retrieval_eval import Cached

    calls = []

    class Counting:
        name = "corpus"

        def retrieve(self, query, k=5):
            calls.append((query, k))
            return [doc("a")]

    cached = Cached(Counting())
    assert cached.retrieve("q", 5) == cached.retrieve("q", 5) and cached.name == "corpus"
    cached.retrieve("q", 20)
    assert calls == [("q", 5), ("q", 20)]
