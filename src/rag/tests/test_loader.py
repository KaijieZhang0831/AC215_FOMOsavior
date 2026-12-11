"""loader.load_jsonl: which lines of the corpus's docs.jsonl become documents to index."""
import json

import pytest

from rag.loader import load_jsonl


def test_only_current_versions_are_loaded(docs_file):
    docs = load_jsonl(str(docs_file))
    assert [d["doc_id"] for d in docs] == ["gh_readme:1", "gh_release:2", "hn_story:3", "gh_readme:4"]
    assert all(d["valid_to"] is None for d in docs)
    assert "Outdated" not in docs[0]["text"]          # the superseded DuckDB README is skipped


def test_meta_string_is_parsed_and_bad_meta_becomes_empty(tmp_path):
    path = tmp_path / "docs.jsonl"
    path.write_text(
        json.dumps({"doc_id": "a", "valid_to": None, "meta": '{"stars": 12}'}) + "\n"
        + json.dumps({"doc_id": "b", "valid_to": None, "meta": "{not json"}) + "\n"
        + json.dumps({"doc_id": "c", "valid_to": None, "meta": {"already": "parsed"}}) + "\n",
        encoding="utf-8")
    a, b, c = load_jsonl(str(path))
    assert a["meta"] == {"stars": 12} and b["meta"] == {} and c["meta"] == {"already": "parsed"}


def test_missing_file_names_the_path(tmp_path):
    with pytest.raises(FileNotFoundError, match="docs.jsonl"):
        load_jsonl(str(tmp_path / "docs.jsonl"))


def test_a_gz_file_is_read_compressed(docs_file, tmp_path):
    import gzip

    packed = tmp_path / "docs.jsonl.gz"
    packed.write_bytes(gzip.compress(docs_file.read_bytes()))
    assert [d["doc_id"] for d in load_jsonl(str(packed))] == [d["doc_id"] for d in load_jsonl(str(docs_file))]
