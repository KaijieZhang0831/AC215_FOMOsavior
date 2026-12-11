"""index.build_index: documents -> chunks -> Chroma, with the metadata retrieval relies on."""
import json

from rag.index import build_index
from rag.store import get_collection

from conftest import SAMPLE_DOCS, corpus_doc


def test_every_chunk_is_stored_with_its_document_fields(indexed):
    collection = get_collection()
    assert indexed == collection.count() > len(SAMPLE_DOCS)      # headings split documents into several chunks
    stored = collection.get(include=["metadatas", "documents"])
    by_doc = {}
    for meta, text in zip(stored["metadatas"], stored["documents"]):
        by_doc.setdefault(meta["doc_id"], []).append((meta, text))
    assert set(by_doc) == {d["doc_id"] for d in SAMPLE_DOCS}
    meta, text = by_doc["gh_release:2"][0]
    assert (meta["doc_type"], meta["repo_name"], meta["source"]) == ("release_note", "ollama/ollama", "github")
    assert meta["title"] == "ollama/ollama v0.40.5" and meta["source_url"] == "https://github.com/ollama/ollama"
    # the embedded text starts with the document's identity, so a query naming the repo finds it
    assert text.startswith("Repository: ollama/ollama\n")
    assert sorted(m["chunk_index"] for m, _ in by_doc["gh_release:2"]) == list(range(len(by_doc["gh_release:2"])))


def test_superseded_versions_are_not_indexed(indexed):
    texts = get_collection().get(include=["documents"])["documents"]
    assert not any("Outdated" in t for t in texts)


def test_indexing_twice_does_not_duplicate_chunks(store, docs_file):
    first = build_index(input_path=str(docs_file))
    second = build_index(input_path=str(docs_file))
    assert first == second == get_collection().count()


def test_documents_without_text_are_skipped(store, tmp_path):
    path = tmp_path / "empty.jsonl"
    docs = [corpus_doc("gh_readme:9", "readme", "a/b", "a/b README", "   "),
            corpus_doc("gh_readme:10", "readme", "c/d", "c/d README", "# c/d\n\nA small tool.")]
    path.write_text("\n".join(json.dumps(d) for d in docs), encoding="utf-8")
    assert build_index(input_path=str(path)) == 1
    assert {m["doc_id"] for m in get_collection().get(include=["metadatas"])["metadatas"]} == {"gh_readme:10"}


def release_docs(tmp_path):
    path = tmp_path / "releases.jsonl"
    docs = [corpus_doc("gh_readme:20", "readme", "e/e", "e/e README", "# e/e\n\nA runtime.")]
    for i in range(1, 5):
        doc = corpus_doc(f"gh_release:20:v{i}", "release_note", "e/e", f"e/e v{i}", f"# v{i}\n\nRelease number {i}.")
        doc["event_time"] = f"2026-10-0{i}T00:00:00"
        docs.append(doc)
    path.write_text("\n".join(json.dumps(d) for d in docs), encoding="utf-8")
    return path


def test_latest_releases_limits_what_is_indexed(store, tmp_path):
    build_index(input_path=str(release_docs(tmp_path)), latest_releases=2)
    indexed_docs = {m["doc_id"] for m in get_collection().get(include=["metadatas"])["metadatas"]}
    assert indexed_docs == {"gh_readme:20", "gh_release:20:v4", "gh_release:20:v3"}


def test_batches_smaller_than_the_corpus_index_the_same_chunks(store, docs_file):
    whole = build_index(input_path=str(docs_file))
    stored = set(get_collection().get()["ids"])
    in_small_batches = build_index(input_path=str(docs_file), batch_size=2)     # several upserts, one left over
    assert whole == in_small_batches == len(stored) == get_collection().count()
    assert set(get_collection().get()["ids"]) == stored
