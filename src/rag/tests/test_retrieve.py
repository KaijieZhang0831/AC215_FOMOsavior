"""retrieve.retrieve: query -> the closest chunks, in the shape the agent's adapter reads."""
from rag.retrieve import format_context, retrieve


def test_closest_chunk_comes_first(indexed):
    results = retrieve("Which cloud models can Ollama run in v0.40.5?", top_k=3)
    assert len(results) == 3
    assert "clef:cloud" in results[0]["text"]
    distances = [r["distance"] for r in results]
    assert distances == sorted(distances) and 0 <= distances[0] < 1     # cosine distance, lower = closer


def test_results_have_the_fields_the_agent_reads(indexed):
    first = retrieve("meilisearch typo tolerance search engine", top_k=1)[0]
    assert {"text", "source", "section", "distance"} <= set(first)
    assert first["source"] == "github" and isinstance(first["distance"], float)


def test_top_k_limits_the_number_of_results(indexed):
    assert len(retrieve("database", top_k=1)) == 1
    assert len(retrieve("database", top_k=50)) == indexed               # never more than the index holds


def test_empty_index_returns_no_results(store):
    assert retrieve("anything", top_k=3) == []


def test_format_context_numbers_each_chunk(indexed):
    text = format_context(retrieve("duckdb installation pip", top_k=2))
    assert text.startswith("[Context 1]\nSource: github\nSection: ") and "[Context 2]" in text


# ---------- document fields and filters ----------

def test_results_carry_the_document_they_came_from(indexed):
    first = retrieve("Which cloud models can Ollama run in v0.40.5?", top_k=1)[0]
    assert (first["doc_id"], first["doc_type"], first["repo_name"]) == ("gh_release:2", "release_note", "ollama/ollama")
    assert first["title"] == "ollama/ollama v0.40.5" and first["source_url"] == "https://github.com/ollama/ollama"
    assert first["section"] == "What's Changed" and isinstance(first["chunk_index"], int)


def test_doc_type_filter_only_returns_that_type(indexed):
    # without a filter the release note wins; restricted to HN stories, the thread about Ollama does
    assert retrieve("ollama large models", top_k=1)[0]["doc_type"] in {"release_note", "hn_story"}
    only_hn = retrieve("ollama large models", top_k=5, doc_type="hn_story")
    assert only_hn and {r["doc_type"] for r in only_hn} == {"hn_story"}
    several = retrieve("ollama large models", top_k=10, doc_type=["hn_story", "release_note"])
    assert {r["doc_type"] for r in several} == {"hn_story", "release_note"}


def test_filters_combine(indexed):
    results = retrieve("search engine", top_k=10, doc_type="readme", repo_name="duckdb/duckdb")
    assert results and {(r["doc_type"], r["repo_name"]) for r in results} == {("readme", "duckdb/duckdb")}
    assert retrieve("search engine", top_k=10, doc_type="hn_story", repo_name="duckdb/duckdb") == []
    by_domain = retrieve("database", top_k=10, domain="search-engines")
    assert {r["repo_name"] for r in by_domain} == {"meilisearch/meilisearch"}


def test_an_open_collection_can_be_reused(indexed):
    from rag.store import get_collection

    collection = get_collection()
    assert retrieve("duckdb", top_k=1, collection=collection) == retrieve("duckdb", top_k=1)


def test_build_where():
    from rag.retrieve import build_where

    assert build_where() is None and build_where(doc_type=[], repo_name="") is None
    assert build_where(doc_type="readme") == {"doc_type": "readme"}
    assert build_where(doc_type=["readme", "hn_story"]) == {"doc_type": {"$in": ["readme", "hn_story"]}}
    assert build_where(doc_type="readme", repo_name="a/b", domain="x") == {
        "$and": [{"doc_type": "readme"}, {"repo_name": "a/b"}, {"domain": "x"}]}
