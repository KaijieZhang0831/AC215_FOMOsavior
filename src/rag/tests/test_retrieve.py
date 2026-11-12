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
