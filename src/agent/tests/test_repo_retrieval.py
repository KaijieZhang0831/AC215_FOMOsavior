"""HttpRetriever with repository names: a question naming a tracked repository is also asked with the
repo_name filter, and a release of a version it names comes first."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import duckdb
import pytest

from agent.retrieval import (HttpRetriever, get_retriever, named_repos, question_versions, release_version,
                             same_line, to_chunk, tracked_repos)

REPOS = ["pola-rs/polars", "yugabyte/yugabyte-db", "cockroachdb/cockroach", "go-gitea/gitea", "astral-sh/uv"]


def part(doc_id: str, section: str = "s", index: int = 5) -> dict:
    """A rag-api result for one chunk of a document."""
    return {"text": f"{section} of {doc_id}", "source": "github", "section": section, "distance": 0.3,
            "doc_id": doc_id, "chunk_index": index,
            "doc_type": "release_note" if doc_id.startswith("gh_release") else "readme", "repo_name": "o/r"}


class Recording(HttpRetriever):
    """HttpRetriever with the service replaced: answers from `plain`, from `only` when filtered to
    repositories, and from `licence` (one README passage per repository) when filtered to READMEs."""

    def __init__(self, plain, only=(), licence=None, **kwargs):
        super().__init__("http://rag", repos=lambda: REPOS, **kwargs)
        self.plain, self.only, self.licence, self.calls = plain, only, licence or {}, []

    def _post(self, query, k, repo_name=None, doc_type=None):
        self.calls.append((k, repo_name) if doc_type is None else (k, repo_name, doc_type))
        if doc_type:
            return [to_chunk(self.licence[repo_name[0]])] if repo_name[0] in self.licence else []
        hits = self.only if repo_name else self.plain
        return [to_chunk(h if isinstance(h, dict) else part(h)) for h in hits][:k]


def ids(chunks):
    return [c.id.rsplit(":", 1)[0] for c in chunks]


@pytest.mark.parametrize("question, names", [
    ("Polars 2.0 is out, what broke?", ["pola-rs/polars"]),
    ("cockroachdb vs yugabytedb: which is open source?", ["yugabyte/yugabyte-db", "cockroachdb/cockroach"]),
    ("Is gitea 28.x safe?", ["go-gitea/gitea"]),
    ("What is uv?", []),                       # names shorter than 3 characters are ignored
    ("Which databases are hot?", []),
])
def test_named_repos(question, names):
    assert named_repos(question, REPOS) == names


def test_named_repos_keeps_the_best_matches():
    assert named_repos("polars gitea cockroachdb", REPOS, n=2) == ["pola-rs/polars", "go-gitea/gitea"]


def test_versions_and_releases():
    assert question_versions("Polars 2.0 from 1.44, vLLM v0.32, Gitea 28.x, python 3") == ["2.0", "1.44", "0.32", "28"]
    assert release_version("gh_release:1:py-2.0.0-rc.1") == "2.0.0"
    assert release_version("gh_release:1:v3_4_12") == "3.4.12"
    assert release_version("gh_readme:1") is None
    assert same_line("2.0.0", "2.0") and same_line("28.2.0", "28") and not same_line("2.10.0", "2.1")


def test_a_question_without_a_repository_is_asked_once_as_before():
    r = Recording(plain=["gh_readme:1", "gh_readme:2"])
    assert ids(r.retrieve("Which databases are hot?", k=5)) == ["gh_readme:1", "gh_readme:2"]
    assert r.calls == [(5, None)]


def test_a_named_repository_adds_a_filtered_search_merged_per_document():
    r = Recording(plain=["gh_readme:9", "gh_readme:1"], only=["gh_readme:1", "gh_release:1:py-1.44.0"])
    hits = r.retrieve("What changed in polars?", k=5)
    assert r.calls == [(20, None), (50, ["pola-rs/polars"])]
    assert ids(hits) == ["gh_readme:1", "gh_readme:9", "gh_release:1:py-1.44.0"]   # found by both comes first


def test_a_release_of_the_named_version_comes_first():
    r = Recording(plain=["gh_readme:1"], only=["gh_release:1:py-2.1.0", "gh_release:1:py-1.44.0",
                                               "gh_release:1:py-2.0.0", "gh_release:1:py-2.0.0"])
    hits = r.retrieve("Polars 2.0 is out, what broke?", k=3)
    assert ids(hits) == ["gh_release:1:py-2.0.0", "gh_readme:1", "gh_release:1:py-2.1.0"]   # once per document


def test_a_named_release_brings_its_breaking_changes_and_start():
    r = Recording(plain=[], only=[part("gh_release:1:py-2.0.0", "Bug fixes", 13), part("gh_readme:1", "Intro", 1),
                                  part("gh_release:1:py-2.0.0", "Docs", 16),
                                  part("gh_release:1:py-2.0.0", "Breaking changes", 3),
                                  part("gh_release:1:py-2.0.0", "Highlights", 0),
                                  part("gh_release:1:py-1.44.0", "Highlights", 0)])
    top, *rest = r.retrieve("Polars 2.0: what broke?", k=3)
    assert top.metadata["sections"] == ["Bug fixes", "Breaking changes", "Highlights"]   # not "Docs"
    assert "Breaking changes of gh_release:1:py-2.0.0" in top.text
    assert [c.metadata.get("sections") for c in rest] == [None, None]   # other documents stay one chunk


def test_a_licence_question_adds_each_repository_s_licence_passage():
    r = Recording(plain=[part("gh_readme:2", "What is it?", 1)],
                  licence={"cockroachdb/cockroach": part("gh_readme:2", "Licensing", 9),
                           "yugabyte/yugabyte-db": part("gh_readme:3", "License", 7)})
    hits = r.retrieve("cockroachdb vs yugabytedb: which one is open source?", k=5)
    assert (1, ["cockroachdb/cockroach"], "readme") in r.calls and (1, ["yugabyte/yugabyte-db"], "readme") in r.calls
    assert [c.metadata.get("sections") for c in hits] == [["Licensing", "What is it?"], None]
    assert ids(hits) == ["gh_readme:2", "gh_readme:3"]


def test_a_failed_licence_search_keeps_the_other_results():
    class Down(Recording):
        def _post(self, query, k, repo_name=None, doc_type=None):
            if doc_type:
                raise OSError("down")
            return super()._post(query, k, repo_name)
    r = Down(plain=["gh_readme:2"])
    assert ids(r.retrieve("is cockroachdb open source?", k=5)) == ["gh_readme:2"]


def test_a_failed_filtered_search_keeps_the_plain_results():
    class Down(Recording):
        def _post(self, query, k, repo_name=None, doc_type=None):
            if repo_name and not doc_type:
                raise OSError("down")
            return super()._post(query, k, repo_name, doc_type)
    r = Down(plain=["gh_readme:9", "gh_release:1:py-2.0.0"])
    hits = r.retrieve("Polars 2.0 is out, what broke?", k=5)
    assert r.calls == [(20, None)]   # the filtered call raised before it was recorded
    assert ids(hits) == ["gh_release:1:py-2.0.0", "gh_readme:9"]   # the named version still comes first


def test_without_a_repository_list_retrieval_is_plain():
    def broken():
        raise duckdb.IOException("no database yet")
    r = Recording(plain=["gh_readme:1"])
    r.repos = broken
    assert ids(r.retrieve("polars 2.0", k=5)) == ["gh_readme:1"] and r.calls == [(5, None)]


def test_the_filter_is_sent_as_repo_name():
    bodies = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            bodies.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            body = json.dumps({"chunks": [part("gh_release:1:py-2.0.0")]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        r = HttpRetriever(f"http://127.0.0.1:{server.server_port}", repos=lambda: REPOS)
        hits = r.retrieve("Polars 2.0?", k=5)
    finally:
        server.shutdown()
    assert bodies == [{"query": "Polars 2.0?", "k": 20},
                      {"query": "Polars 2.0?", "k": 50, "repo_name": ["pola-rs/polars"]}]
    assert ids(hits) == ["gh_release:1:py-2.0.0"]


def test_tracked_repos_reads_the_database_once(tmp_path, monkeypatch):
    db = tmp_path / "fomo.duckdb"
    con = duckdb.connect(str(db))
    con.execute("CREATE TABLE repos AS SELECT 'pola-rs/polars' AS repo_name")
    con.close()
    load = tracked_repos(db)
    assert load() == ["pola-rs/polars"] and load() is load()
    monkeypatch.setenv("FOMO_RETRIEVER", "http")
    monkeypatch.setenv("FOMO_RETRIEVER_URL", "http://rag-api:8001")
    assert get_retriever().repos is not None
