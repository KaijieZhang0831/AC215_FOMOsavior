"""scope.select_documents: which corpus documents go into the vector index."""
import pytest

from rag.scope import select_documents, summary

from conftest import corpus_doc


def release(repo: str, version: str, day: int) -> dict:
    doc = corpus_doc(f"gh_release:{repo}:{version}", "release_note", repo, f"{repo} {version}", f"# {version}\n\nChanges.")
    doc["event_time"] = f"2026-10-{day:02d}T00:00:00"
    return doc


README = corpus_doc("gh_readme:1", "readme", "a/a", "a/a README", "# a/a\n\nA tool.")
STORY = corpus_doc("hn_story:1", "hn_story", "a/a", "Show HN: a/a", "# Show HN\n\nA thread.", source="hn")
A = [release("a/a", f"v{i}", day=i) for i in range(1, 6)]          # v1 (oldest) .. v5 (newest)
B = [release("b/b", "v1", day=3)]
DOCS = [A[2], README, A[0], B[0], A[4], STORY, A[1], A[3]]           # deliberately not in date order


def ids(docs: list[dict]) -> list[str]:
    return [d["doc_id"] for d in docs]


def test_no_limit_keeps_every_document():
    assert select_documents(DOCS) == DOCS


def test_only_the_newest_release_notes_of_each_repository_are_kept():
    kept = select_documents(DOCS, latest_releases=2)
    assert set(ids(kept)) == {"gh_readme:1", "hn_story:1", "gh_release:a/a:v5", "gh_release:a/a:v4", "gh_release:b/b:v1"}


def test_readmes_and_stories_are_always_kept():
    assert ids(select_documents(DOCS, latest_releases=0)) == ["gh_readme:1", "hn_story:1"]


def test_the_original_order_is_kept():
    kept = select_documents(DOCS, latest_releases=3)
    assert ids(kept) == [d["doc_id"] for d in DOCS if d in kept]
    assert ids(kept)[0] == "gh_release:a/a:v3"


def test_a_repository_with_fewer_releases_keeps_all_of_them():
    assert "gh_release:b/b:v1" in ids(select_documents(DOCS, latest_releases=10))
    assert len(select_documents(DOCS, latest_releases=10)) == len(DOCS)


def test_same_day_releases_are_ordered_by_id_not_by_input_order():
    x, y = release("c/c", "v1", day=9), release("c/c", "v2", day=9)
    assert ids(select_documents([x, y], latest_releases=1)) == ids(select_documents([y, x], latest_releases=1))


def test_a_release_without_a_date_counts_as_oldest():
    undated = release("d/d", "v0", day=1)
    undated["event_time"] = None
    dated = release("d/d", "v1", day=1)
    assert ids(select_documents([undated, dated], latest_releases=1)) == ["gh_release:d/d:v1"]


def test_a_negative_limit_is_an_error():
    with pytest.raises(ValueError, match="latest_releases"):
        select_documents(DOCS, latest_releases=-1)


def test_summary_counts_documents_by_type():
    assert summary(select_documents(DOCS, latest_releases=1)) == {"hn_story": 1, "readme": 1, "release_note": 2}
