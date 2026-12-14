"""HybridRetriever: keyword and vector rankings merged by reciprocal rank fusion, per document."""
import threading

import duckdb
import pytest

from agent import workflow
from agent.contracts import Chunk
from agent.retrieval import OPENING_CHARS, HybridRetriever, KeywordRetriever, document_id, get_retriever, to_chunk


def doc(doc_id: str, text: str = "the start of the document") -> Chunk:
    """A keyword hit: one whole corpus document."""
    return Chunk(id=doc_id, text=text, source="readme", title=doc_id, repo="o/r")


def part(doc_id: str, section: str, text: str | None = None) -> Chunk:
    """A vector hit: one chunk of a document, as to_chunk() builds it from a rag result."""
    return to_chunk({"text": text or f"{section} of {doc_id}", "source": "github", "section": section, "distance": 0.3,
                     "doc_id": doc_id, "doc_type": "readme", "title": doc_id, "repo_name": "o/r"})


class Stub:
    def __init__(self, name: str, chunks: list[Chunk] | None = None, error: Exception | None = None):
        self.name, self.chunks, self.error, self.asked = name, chunks or [], error, []

    def retrieve(self, query: str, k: int = 5) -> list[Chunk]:
        self.asked.append(k)
        if self.error:
            raise self.error
        return self.chunks[:k]


def hybrid(keyword: list[Chunk], vector: list[Chunk], **kwargs) -> HybridRetriever:
    """Equal weights and two chunks per document unless a test says otherwise: the mechanics are easiest to
    read that way. The production defaults have their own test."""
    kwargs.setdefault("weights", (1, 1))
    kwargs.setdefault("per_document", 2)
    return HybridRetriever(Stub("corpus", keyword), Stub("http", vector), **kwargs)


def test_the_defaults_are_the_measured_setting():
    h = HybridRetriever(Stub("corpus", [doc("k")]), Stub("http", [part("long", s) for s in "ABC"] + [part("v", "A")]))
    assert (h.weights, h.per_document, h.pool, h.rrf_k) == ((1.0, 10.0), 1, 20, 60)
    assert docs(h.retrieve("q", k=5)) == ["long", "v", "k"]          # one chunk per document, vector hits first


def docs(chunks: list[Chunk]) -> list[str]:
    return [document_id(c) for c in chunks]


def test_document_id_of_both_kinds_of_hit():
    assert document_id(doc("gh_readme:1")) == "gh_readme:1"
    assert document_id(part("gh_release:658928958:v0.40.5", "Fixes")) == "gh_release:658928958:v0.40.5"


def test_a_document_both_retrievers_find_comes_first():
    h = hybrid(keyword=[doc("a"), doc("both")], vector=[part("c", "Intro"), part("both", "Usage")])
    hits = h.retrieve("q", k=3)
    assert docs(hits)[0] == "both" and set(docs(hits)) == {"both", "a", "c"}
    assert hits[0].metadata["retrievers"] == ["keyword", "vector"]
    assert hits[0].score == pytest.approx(1 / 62 + 1 / 62, abs=1e-5)       # second in both lists, rrf_k = 60


def test_the_relevant_chunk_is_returned_not_the_start_of_the_document():
    h = hybrid(keyword=[doc("a", text="the start of the document")], vector=[part("a", "Changelog", "what changed")])
    (hit,) = h.retrieve("q")
    assert hit.text == "what changed" and hit.metadata["section"] == "Changelog"


def test_a_keyword_only_document_is_returned_whole():
    (hit,) = hybrid(keyword=[doc("a")], vector=[]).retrieve("q")
    assert hit.text == "the start of the document" and hit.metadata["retrievers"] == ["keyword"]


def test_ranks_are_counted_per_document_not_per_chunk():
    # three chunks of "long" must not push "other" down to rank 4 of the vector list
    h = hybrid(keyword=[], vector=[part("long", "A"), part("long", "B"), part("long", "C"), part("other", "A")])
    hits = h.retrieve("q", k=5)
    by_doc = {document_id(c): c.score for c in hits}
    assert by_doc["long"] == pytest.approx(1 / 61, abs=1e-5) and by_doc["other"] == pytest.approx(1 / 62, abs=1e-5)


def test_one_document_cannot_fill_the_context():
    h = hybrid(keyword=[], vector=[part("long", s) for s in "ABCD"] + [part("other", "A")])
    assert docs(h.retrieve("q", k=5)) == ["long", "long", "other"]            # per_document = 2
    h = hybrid(keyword=[], vector=[part("long", s) for s in "ABCD"], per_document=1)
    assert len(h.retrieve("q", k=5)) == 1


def test_k_limits_the_result_and_each_retriever_is_asked_for_the_pool():
    h = hybrid(keyword=[doc(f"k{i}") for i in range(10)], vector=[part(f"v{i}", "A") for i in range(10)], pool=7)
    assert len(h.retrieve("q", k=4)) == 4
    assert h.keyword.asked == [7] and h.vector.asked == [7]


def test_ties_keep_the_keyword_hit_first():
    assert docs(hybrid(keyword=[doc("k")], vector=[part("v", "A")]).retrieve("q")) == ["k", "v"]


def test_no_hits_is_an_empty_list():
    h = hybrid(keyword=[], vector=[])
    assert h.retrieve("q") == [] and h.last_error is None


def test_a_failing_rag_service_falls_back_to_keyword_results():
    h = HybridRetriever(Stub("corpus", [doc("a"), doc("b")]), Stub("http", error=OSError("connection refused")))
    assert docs(h.retrieve("q")) == ["a", "b"]
    assert h.last_error == "http: OSError: connection refused"


def test_a_failing_keyword_retriever_falls_back_to_vector_results():
    h = HybridRetriever(Stub("corpus", error=FileNotFoundError("no docs.jsonl")), Stub("http", [part("a", "A")]))
    assert docs(h.retrieve("q")) == ["a"] and h.last_error.startswith("corpus: FileNotFoundError")


def test_the_error_is_cleared_by_the_next_good_request():
    vector = Stub("http", error=OSError("down"))
    h = HybridRetriever(Stub("corpus", [doc("a")]), vector)
    h.retrieve("q")
    vector.error = None
    h.retrieve("q")
    assert h.last_error is None


def test_both_failing_is_an_error():
    h = HybridRetriever(Stub("corpus", error=OSError("x")), Stub("http", error=OSError("y")))
    with pytest.raises(RuntimeError, match="both retrievers failed"):
        h.retrieve("q")


def test_last_error_belongs_to_the_request_thread():
    h = HybridRetriever(Stub("corpus", [doc("a")]), Stub("http", error=OSError("down")))
    h.retrieve("q")
    seen = []
    thread = threading.Thread(target=lambda: seen.append(h.last_error))
    thread.start()
    thread.join()
    assert seen == [None] and h.last_error is not None


def test_get_retriever_builds_hybrid_from_the_environment(tmp_path, monkeypatch):
    (tmp_path / "docs.jsonl").write_text("", encoding="utf-8")
    monkeypatch.setenv("FOMO_RETRIEVER", "hybrid")
    monkeypatch.setenv("FOMO_CORPUS_DIR", str(tmp_path))
    monkeypatch.delenv("FOMO_RETRIEVER_URL", raising=False)
    with pytest.raises(ValueError, match="FOMO_RETRIEVER_URL"):
        get_retriever()
    monkeypatch.setenv("FOMO_RETRIEVER_URL", "http://rag-api:8001")
    r = get_retriever()
    assert (r.name, r.keyword.name, r.vector.name, r.vector.url) == ("hybrid", "corpus", "http", "http://rag-api:8001")


def test_the_workflow_records_a_degraded_retrieval_and_still_uses_the_chunks():
    h = HybridRetriever(Stub("corpus", [doc("a")]), Stub("http", error=OSError("down")))
    resp = workflow.run("what is a?", duckdb.connect(), llm=lambda prompt: "not json", retriever=h)
    assert resp.trace.retrieved_ids == ["a"]
    assert resp.trace.retrieval_error == "http: OSError: down"


def test_weights_scale_each_list():
    h = hybrid(keyword=[doc("k")], vector=[part("v", "A")], weights=(1, 3))
    hits = h.retrieve("q")
    assert docs(hits) == ["v", "k"]
    assert hits[0].score == pytest.approx(3 / 61, abs=1e-5) and hits[1].score == pytest.approx(1 / 61, abs=1e-5)


def test_a_heavy_vector_weight_keeps_every_vector_hit_above_keyword_only_hits():
    keyword = [doc(f"k{i}") for i in range(20)]
    vector = [part(f"v{i}", "A") for i in range(20)]
    assert docs(hybrid(keyword, vector, weights=(1, 3)).retrieve("q", k=20)) == [f"v{i}" for i in range(20)]
    assert docs(hybrid(keyword, vector[:2], weights=(1, 3)).retrieve("q", k=4)) == ["v0", "v1", "k0", "k1"]   # filled up


def test_a_zero_weight_turns_one_side_off_but_it_still_backs_up_a_failure():
    assert docs(hybrid(keyword=[doc("k")], vector=[part("v", "A")], weights=(0, 1)).retrieve("q"))[0] == "v"
    h = HybridRetriever(Stub("corpus", [doc("k")]), Stub("http", error=OSError("down")), weights=(0, 1))
    assert docs(h.retrieve("q")) == ["k"]


@pytest.mark.parametrize("weights", [(-1, 1), (0, 0)])
def test_bad_weights_are_refused(weights):
    with pytest.raises(ValueError, match="weights"):
        hybrid([], [], weights=weights)


def test_weights_come_from_the_environment(tmp_path, monkeypatch):
    from agent.retrieval import hybrid_weights

    assert hybrid_weights(None) == (1.0, 10.0) and hybrid_weights("1:3") == (1.0, 3.0)
    with pytest.raises(ValueError, match="FOMO_HYBRID_WEIGHTS"):
        hybrid_weights("heavy")
    (tmp_path / "docs.jsonl").write_text("", encoding="utf-8")
    for name, value in (("FOMO_RETRIEVER", "hybrid"), ("FOMO_CORPUS_DIR", str(tmp_path)),
                        ("FOMO_RETRIEVER_URL", "http://rag-api:8001"), ("FOMO_HYBRID_WEIGHTS", "1:4")):
        monkeypatch.setenv(name, value)
    assert get_retriever().weights == (1.0, 4.0)


# ---------- a README answered by a later chunk also gets its opening ----------

def indexed(doc_id: str, section: str, index: int | None, doc_type: str = "readme", text: str | None = None) -> Chunk:
    """A vector hit with its place in the document (chunk_index), as the rag service returns it."""
    d = {"text": text or f"{section} of {doc_id}", "source": "github", "section": section, "distance": 0.3,
         "doc_id": doc_id, "doc_type": doc_type, "title": doc_id, "repo_name": "astral-sh/uv"}
    if index is not None:
        d["chunk_index"] = index
    return to_chunk(d)


UV_START = "uv\n\nAn extremely fast Python package and project manager, written in Rust."
FAQ = "Is uv ready for production?\n\nYes, uv is stable and widely used in production."


def corpus(*chunks: Chunk) -> KeywordRetriever:
    return KeywordRetriever(list(chunks), name="corpus")


def test_a_later_readme_chunk_gets_the_readme_opening_in_front():
    """The case seen live: "What is uv?" matched the FAQ chunk, and the opening that says what uv is was left out."""
    faq = indexed("gh_readme:1", "Is uv ready for production?", 18, text=FAQ)
    h = HybridRetriever(corpus(doc("gh_readme:1", text=UV_START)), Stub("http", [faq]))
    (hit,) = h.retrieve("What is uv?")
    assert hit.text == f"{UV_START}\n\n{FAQ}" and hit.metadata["opening"] is True
    assert hit.id == faq.id and hit.metadata["section"] == "Is uv ready for production?"   # still the matched chunk


def test_the_opening_changes_no_ranking():
    vector = [indexed("gh_readme:1", "FAQ", 18), indexed("gh_release:1:v1", "Fixes", 3, "release_note")]
    keyword = [doc("gh_readme:9"), doc("gh_readme:1", text=UV_START)]
    class WithDocuments(Stub):   # the same keyword hits, plus the lookup of a document's start
        def document(self, doc_id):
            return next((c for c in self.chunks if c.id == doc_id), None)
    with_opening = HybridRetriever(WithDocuments("corpus", keyword), Stub("http", vector)).retrieve("q", k=5)
    without = HybridRetriever(Stub("corpus", keyword), Stub("http", vector)).retrieve("q", k=5)
    assert with_opening[0].metadata["opening"] is True   # the README did get its opening
    assert [c.id for c in with_opening] == [c.id for c in without]
    assert [c.score for c in with_opening] == [c.score for c in without]


@pytest.mark.parametrize("hit", [
    indexed("gh_readme:1", "uv", 0),                                   # the opening itself
    indexed("gh_readme:1", "FAQ", None),                               # place in the document unknown
    indexed("gh_readme:1", "Fixes", 4, doc_type="release_note"),       # not a README
], ids=["opening", "unknown-index", "release-note"])
def test_nothing_is_added_when_it_is_not_needed(hit):
    (out,) = HybridRetriever(corpus(doc("gh_readme:1", text=UV_START)), Stub("http", [hit])).retrieve("q")
    assert out.text == hit.text and "opening" not in out.metadata


def test_without_the_document_start_the_chunk_is_returned_as_before():
    faq = indexed("gh_readme:1", "FAQ", 18, text=FAQ)
    for keyword in (Stub("corpus", []), corpus(doc("gh_readme:other"))):   # no document() / document not there
        (out,) = HybridRetriever(keyword, Stub("http", [faq])).retrieve("q")
        assert out.text == FAQ

    class Broken(KeywordRetriever):
        def document(self, doc_id):
            raise OSError("corpus unreadable")
    (out,) = HybridRetriever(Broken([], name="corpus"), Stub("http", [faq])).retrieve("q")
    assert out.text == FAQ


def test_the_opening_is_cut_to_its_limit():
    long_start = "uv " + "word " * 1000
    faq = indexed("gh_readme:1", "FAQ", 18, text=FAQ)
    (out,) = HybridRetriever(corpus(doc("gh_readme:1", text=long_start)), Stub("http", [faq])).retrieve("q")
    opening = out.text[: -len(FAQ) - 2]
    assert len(opening) <= OPENING_CHARS + 2 and opening.endswith(" …") and out.text.endswith(FAQ)


def test_with_two_chunks_per_document_the_opening_is_added_once():
    parts = [indexed("gh_readme:1", "FAQ", 18, text=FAQ), indexed("gh_readme:1", "Platforms", 17)]
    h = HybridRetriever(corpus(doc("gh_readme:1", text=UV_START)), Stub("http", parts), per_document=2)
    first, second = h.retrieve("q", k=5)
    assert first.text.startswith(UV_START) and not second.text.startswith(UV_START)


def test_keyword_retriever_looks_up_a_document_by_id():
    k = corpus(doc("gh_readme:1"), doc("gh_readme:2", text="two"))
    assert k.document("gh_readme:2").text == "two" and k.document("missing") is None
