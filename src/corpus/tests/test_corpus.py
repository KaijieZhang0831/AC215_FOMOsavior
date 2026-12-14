"""Offline tests: a fake GitHub (REST + GraphQL), HN (Algolia + Firebase) and deps.dev drive the corpus
pipeline against a temp DuckDB."""
import base64
import hashlib
import json
import os
import re
from datetime import datetime, timedelta

import pytest

from corpus import db, rank as rk
from corpus.client import Client
from corpus.config import Area
from corpus.pipeline import run_all
from corpus.scheduler import hn_thread_due, release_interval_hours, tier
from corpus.store import make_doc

NOW = datetime(2026, 10, 15, 12, 0, 0)
README = "# uv\n\n[![badge](https://img.shields.io/x)](https://x)\n\nAn extremely fast Python package manager.\n\n<img src='logo.png'>\n\n## Install\n\ncurl -LsSf https://astral.sh/uv/install.sh | sh\n"
T0 = 1791500000  # 2026-10-09, inside the 365-day backfill window relative to NOW


class FakeResp:
    def __init__(self, data, status=200, etag=None, links=None, url=""):
        self._data, self.status_code, self.url = data, status, url
        self.headers = {"X-RateLimit-Remaining": "4999"}
        if etag:
            self.headers["ETag"] = etag
        self.links = links or {}

    def json(self):
        return self._data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class FakeSession:
    def __init__(self):
        self.headers = {}
        self.readme = README
        self.head_oid = "aaa111"
        self.pushed_at = "2026-10-14T12:00:00Z"
        self.latest_tag = "0.9.0"
        self.releases = [{"tag_name": "0.9.0", "name": "0.9.0", "html_url": "https://github.com/astral-sh/uv/releases/tag/0.9.0",
                          "published_at": "2026-10-10T00:00:00Z", "body": "## Highlights\n\n" + "Faster resolver. " * 20,
                          "draft": False, "prerelease": False, "author": {"login": "zanie"}},
                         {"tag_name": "0.8.0", "name": None, "html_url": "https://github.com/astral-sh/uv/releases/tag/0.8.0",
                          "published_at": "2026-09-01T00:00:00Z", "body": "see changelog", "draft": False, "prerelease": False}]
        self.hn_hits = [{"objectID": "101", "title": "uv: a fast Python package manager", "url": "https://github.com/astral-sh/uv", "points": 120, "created_at_i": T0},
                        {"objectID": "102", "title": "uv-extras", "url": "https://github.com/astral-sh/uv-extras", "points": 300, "created_at_i": T0 + 1},
                        {"objectID": "103", "title": "a uv issue", "url": "https://github.com/astral-sh/uv/issues/1", "points": 2, "created_at_i": T0 + 2},
                        {"objectID": "104", "title": "Show HN: uv 0.9 with a new resolver", "url": "https://docs.astral.sh/uv/blog/0.9", "points": 150, "created_at_i": T0 + 3},
                        {"objectID": "105", "title": "UV light kills germs", "url": "https://example.com/uv-light", "points": 500, "created_at_i": T0 + 4}]
        self.hn_items = {101: {"id": 101, "title": "uv: a fast Python package manager", "url": "https://github.com/astral-sh/uv",
                               "author": "pg", "points": 120, "created_at": "2026-10-09T08:00:00Z", "text": None,
                               "children": [{"author": "a", "text": "Great tool, <i>very</i> fast &amp; reliable.", "children": [{"text": "agree", "children": []}]},
                                            {"author": "b", "text": "How does it compare to poetry?", "children": []}]},
                         104: {"id": 104, "title": "Show HN: uv 0.9 with a new resolver", "url": "https://docs.astral.sh/uv/blog/0.9",
                               "author": "zanie", "points": 150, "created_at": "2026-10-14T08:00:00Z", "text": "We rewrote the resolver.",
                               "children": [{"author": "c", "text": "Nice work, the lockfile format is much cleaner now.", "children": []}]}}
        self.firebase = {}   # id -> {"score", "descendants"}; default: unchanged from stored meta
        self.search_items = []
        self.star_history = [{"week": int((NOW - timedelta(days=d)).timestamp()) // 86400 * 86400, "total": 7, "days": [1, 1, 1, 1, 1, 1, 1]}
                             for d in range(6, 60, 7)]
        self.calls = []

    # ---- GraphQL ----
    def post(self, url, json=None, timeout=None):
        self.calls.append(("POST", url))
        if getattr(self, "fail_posts", 0) > 0:
            self.fail_posts -= 1
            return FakeResp({"message": "bad gateway"}, 502, url=url)
        q = json["query"]
        data = {"rateLimit": {"cost": 1, "remaining": 4999}}
        for alias, owner, name in re.findall(r'(r\d+): repository\(owner: "([^"]+)", name: "([^"]+)"\)', q):
            data[alias] = self._node(f"{owner}/{name}")
        return FakeResp({"data": data}, url=url)

    def _node(self, full):
        if full == "astral-sh/uv":
            return {"databaseId": 42, "nameWithOwner": "astral-sh/uv", "description": "Fast Python packaging",
                    "homepageUrl": "https://docs.astral.sh/uv", "isArchived": False, "isFork": False, "pushedAt": self.pushed_at,
                    "stargazerCount": 90000, "primaryLanguage": {"name": "Rust"}, "licenseInfo": {"spdxId": "MIT"},
                    "repositoryTopics": {"nodes": [{"topic": {"name": t}} for t in ["python", "packaging", "package-manager", "uv"]]},
                    "defaultBranchRef": {"target": {"oid": self.head_oid}},
                    "latestRelease": {"tagName": self.latest_tag, "publishedAt": "2026-10-10T00:00:00Z"}}
        if full == "pypa/pip":
            return {"databaseId": 7, "nameWithOwner": "pypa/pip", "description": "The Python package installer", "homepageUrl": "https://pip.pypa.io",
                    "isArchived": False, "isFork": False, "pushedAt": "2026-10-01T00:00:00Z", "stargazerCount": 10000,
                    "primaryLanguage": {"name": "Python"}, "licenseInfo": {"spdxId": "MIT"},
                    "repositoryTopics": {"nodes": [{"topic": {"name": t}} for t in ["python", "packaging", "package-manager", "pip"]]},
                    "defaultBranchRef": {"target": {"oid": "bbb222"}}, "latestRelease": None}
        return None

    # ---- REST ----
    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append(("GET", url))
        headers, params = headers or {}, params or {}
        if url.endswith("/rate_limit"):
            return FakeResp({"resources": {"core": {"remaining": 4000, "reset": 0}, "search": {"remaining": 30}}}, url=url)
        if getattr(self, "limit_once", False) and "api.github.com/repos/" in url:
            self.limit_once = False
            resp = FakeResp({"message": "API rate limit exceeded"}, 403, url=url)
            resp.headers = {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "0"}
            return resp
        if url.endswith("/repos/astral-sh/uv/readme"):
            body = {"name": "README.md", "path": "README.md", "sha": hashlib.sha1(self.readme.encode()).hexdigest(),
                    "html_url": "https://github.com/astral-sh/uv/blob/main/README.md",
                    "content": base64.b64encode(self.readme.encode()).decode()}
            return self._gh(body, headers, url)
        if url.endswith("/repos/pypa/pip/readme"):
            return self._gh({"name": "README.rst", "path": "README.rst", "sha": "x", "html_url": "u",
                             "content": base64.b64encode(b"# pip\n\nThe Python package installer, used by millions of developers every day.\n").decode()}, headers, url)
        if url.endswith("/releases"):
            page = params.get("page", 1)
            if "pypa/pip" in url:
                return self._gh([], headers, url)
            return self._gh(self.releases if page == 1 else [], headers, url)
        if url.endswith("/stargazers/history"):
            repo = url.split("/repos/", 1)[1].rsplit("/stargazers", 1)[0]
            return FakeResp(getattr(self, "history_by_repo", {}).get(repo, self.star_history), url=url)
        if "api.github.com/search/repositories" in url:
            self.queries = getattr(self, "queries", []) + [params["q"]]
            if "in:name,description" in params["q"]:     # keyword search: repos without topics show up here only
                return FakeResp({"items": getattr(self, "keyword_items", [])}, url=url)
            return FakeResp({"items": self.search_items}, url=url)
        if "api.deps.dev" in url:
            return FakeResp({"versions": [{"versionKey": {"system": "PYPI", "name": "pixi"}}]}, url=url) if "pixi" in url else FakeResp({}, 404, url=url)
        if "hn.algolia.com/api/v1/search" in url:
            since = self.last_since = int(params["numericFilters"].split(">")[1])
            attr = params.get("restrictSearchableAttributes")
            q = params["query"].lower()
            hits = [h for h in self.hn_hits if h["created_at_i"] > since
                    and (q in h["url"].lower() if attr == "url" else q in h["title"].lower())]
            return FakeResp({"hits": hits}, url=url)
        if "hn.algolia.com/api/v1/items/" in url:
            sid = int(url.rsplit("/", 1)[1])
            return FakeResp(self.hn_items[sid], url=url) if sid in self.hn_items else FakeResp({}, 404, url=url)
        if "hacker-news.firebaseio.com" in url:
            sid = int(url.rsplit("/", 1)[1].split(".")[0])
            if sid in self.firebase:
                return FakeResp(self.firebase[sid], url=url)
            it = self.hn_items[sid]
            return FakeResp({"id": sid, "score": it["points"], "descendants": _count(it)}, url=url)
        raise AssertionError(f"unexpected url {url}")

    def _gh(self, body, headers, url):
        etag = 'W/"' + hashlib.sha1(json.dumps(body, sort_keys=True).encode()).hexdigest()[:12] + '"'
        if headers.get("If-None-Match") == etag:
            return FakeResp(None, 304, etag, url=url)
        return FakeResp(body, 200, etag, url=url)


def _count(node):
    return sum(1 + _count(c) for c in node.get("children", []))


UV = [("astral-sh/uv", "python-packaging")]


@pytest.fixture
def con(tmp_path):
    c = db.connect(tmp_path / "corpus.duckdb")
    yield c
    c.close()


def docs(con, doc_type=None):
    q = "SELECT doc_id, text, valid_to, meta FROM doc" + (f" WHERE doc_type = '{doc_type}'" if doc_type else "") + " ORDER BY doc_id, valid_from"
    return con.execute(q).fetchall()


def test_first_run_collects_and_cleans(con):
    fake = FakeSession()
    client = Client(con, token="", session=fake)
    counts, visited = run_all(con, client, UV, NOW, log=lambda s: None)
    assert visited == 1
    assert counts == {"new": 3, "changed": 0, "unchanged": 0}  # readme + 1 release (other too short) + 1 story

    readme = docs(con, "readme")[0]
    assert readme[0] == "gh_readme:42" and "shields.io" not in readme[1] and "<img" not in readme[1]
    assert "curl -LsSf" in readme[1]
    assert json.loads(readme[3])["topics"] == ["python", "packaging", "package-manager", "uv"]
    assert [d[0] for d in docs(con, "release_note")] == ["gh_release:42:0.9.0"]

    stories = {d[0]: d for d in docs(con, "hn_story")}
    assert set(stories) == {"hn_story:101"}            # 102 wrong repo, 103 too few points; "uv" is too short for a title search
    assert "very fast & reliable" in stories["hn_story:101"][1] and "<i>" not in stories["hn_story:101"][1]
    assert json.loads(stories["hn_story:101"][3])["num_comments"] == 3
    assert con.execute("SELECT count(*) FROM doc WHERE repo_id = 42 AND domain = 'python-packaging' AND event_time IS NOT NULL").fetchone()[0] == 3
    since = json.loads(con.execute("SELECT cursor FROM source_cursor WHERE source = 'hn'").fetchone()[0])["since"]
    assert since == T0 + 2                                            # newest matching post, not the backfill start
    # 1 GraphQL point + readme + releases page 1 (no Link header -> no page 2) = 3 points; HN is free
    assert client.quota_used == 3


def test_title_search_for_longer_names(con, monkeypatch):
    from corpus.sources import hn
    monkeypatch.setattr(hn, "MIN_NAME_LEN", 2)
    fake = FakeSession()
    counts, _ = run_all(con, Client(con, token="", session=fake), UV, NOW, log=lambda s: None)
    stories = {d[0]: json.loads(d[3]) for d in docs(con, "hn_story")}
    assert set(stories) == {"hn_story:101", "hn_story:104"}          # 104 links to the project's own site; 105 (UV light) rejected
    assert stories["hn_story:104"]["matched_by"] == "title"
    since = json.loads(con.execute("SELECT cursor FROM source_cursor WHERE source = 'hn'").fetchone()[0])["since"]
    assert since == T0 + 4


def test_second_run_costs_one_point(con):
    fake = FakeSession()
    run_all(con, Client(con, token="", session=fake), UV, NOW, log=lambda s: None)
    # scheduled run: nothing moved -> only the GraphQL state check, no README / release requests
    fake.calls.clear()
    client = Client(con, token="", session=fake)
    run_all(con, client, UV, NOW + timedelta(hours=6), log=lambda s: None)
    assert client.quota_used == 1
    assert not any("readme" in u or "releases" in u for m, u in fake.calls if m == "GET")
    # forced run: conditional requests answer 304, still 1 point
    client = Client(con, token="", session=fake)
    counts, _ = run_all(con, client, UV, NOW + timedelta(hours=6), force=True, log=lambda s: None)
    assert client.quota_used == 1 and counts["new"] == 0 and counts["changed"] == 0
    assert len(docs(con)) == 3


def test_push_triggers_readme_check_and_change_makes_version(con):
    fake = FakeSession()
    run_all(con, Client(con, token="", session=fake), UV, NOW, log=lambda s: None)
    # a push that did not touch the README: conditional GET -> 304, free
    fake.head_oid = "ccc333"
    client = Client(con, token="", session=fake)
    run_all(con, client, UV, NOW + timedelta(hours=6), log=lambda s: None)
    assert any("readme" in u for m, u in fake.calls[-5:] if m == "GET") and client.quota_used == 1
    # a push that changed the README: new version, old one closed
    fake.head_oid, fake.readme = "ddd444", README + "\n## New section\n\nSomething changed.\n"
    later = NOW + timedelta(days=1)
    counts, _ = run_all(con, Client(con, token="", session=fake), UV, later, log=lambda s: None)
    assert counts["changed"] == 1
    versions = docs(con, "readme")
    assert len(versions) == 2 and versions[0][2] == later and versions[1][2] is None and "New section" in versions[1][1]


def test_new_release_tag_triggers_fetch(con):
    fake = FakeSession()
    run_all(con, Client(con, token="", session=fake), UV, NOW, log=lambda s: None)
    fake.latest_tag = "0.10.0"
    fake.releases.insert(0, {"tag_name": "0.10.0", "name": "0.10.0", "html_url": "https://github.com/astral-sh/uv/releases/tag/0.10.0",
                             "published_at": "2026-10-15T09:00:00Z", "body": "## Breaking\n\n" + "Lockfile v2. " * 20,
                             "draft": False, "prerelease": False, "author": {"login": "zanie"}})
    counts, _ = run_all(con, Client(con, token="", session=fake), UV, NOW + timedelta(hours=1), log=lambda s: None)
    assert counts["new"] == 1 and "gh_release:42:0.10.0" in [d[0] for d in docs(con, "release_note")]


def test_release_interval_follows_cadence():
    assert release_interval_hours(0) == 30 * 24                 # no releases: monthly check
    assert 50 < release_interval_hours(40) < 65                 # ~monthly releases... 40/yr -> ~2.4 days
    assert release_interval_hours(1000) == 6                    # daily releases: 6 h floor


def test_hn_refresh_uses_firebase_precheck(con, monkeypatch):
    from corpus.sources import hn
    monkeypatch.setattr(hn, "MIN_NAME_LEN", 2)   # so the 1-day-old story 104 is in the corpus
    fake = FakeSession()
    run_all(con, Client(con, token="", session=fake), UV, NOW, log=lambda s: None)
    # story 104 is 1 day old -> due every run; Firebase says nothing moved -> no Algolia item fetch
    fake.calls.clear()
    counts, _ = run_all(con, Client(con, token="", session=fake), UV, NOW + timedelta(days=1), force=True, log=lambda s: None)
    assert counts["unchanged"] >= 1 and not any("items/104" in u for _, u in fake.calls)
    # thread grew -> Firebase differs -> re-fetched -> new version
    fake.hn_items[104]["children"].append({"author": "d", "text": "Switched our CI to it last week.", "children": []})
    fake.calls.clear()
    counts, _ = run_all(con, Client(con, token="", session=fake), UV, NOW + timedelta(days=1, hours=6), force=True, log=lambda s: None)
    assert counts["changed"] == 1 and any("items/104" in u for _, u in fake.calls)
    assert len([d for d in docs(con, "hn_story") if d[0] == "hn_story:104"]) == 2


def test_hn_thread_schedule():
    assert hn_thread_due(NOW - timedelta(hours=30), NOW - timedelta(hours=1), NOW)            # < 2 days: every run
    assert not hn_thread_due(NOW - timedelta(days=4), NOW - timedelta(hours=6), NOW)           # settling: daily
    assert hn_thread_due(NOW - timedelta(days=4), NOW - timedelta(hours=30), NOW)
    assert not hn_thread_due(NOW - timedelta(days=10), None, NOW)                              # frozen


def test_graphql_5xx_is_retried(con, monkeypatch):
    import corpus.client as cl
    monkeypatch.setattr(cl.time, "sleep", lambda s: None)
    fake = FakeSession()
    fake.fail_posts = 2
    counts, _ = run_all(con, Client(con, token="", session=fake), UV, NOW, log=lambda s: None)
    assert counts["new"] == 3 and len([c for c in fake.calls if c[0] == "POST"]) == 3


def test_missing_repo_is_marked_gone(con):
    fake = FakeSession()
    counts, _ = run_all(con, Client(con, token="", session=fake), [("gone/repo", "d")], NOW, log=lambda s: None)
    assert counts["new"] == 0
    assert con.execute("SELECT last_status FROM source_cursor WHERE source = 'gh_repo'").fetchone()[0] == "gone"


def test_tiers():
    assert tier(NOW - timedelta(days=1), False, NOW) == "hot"
    assert tier(NOW - timedelta(days=20), False, NOW) == "warm"
    assert tier(NOW - timedelta(days=200), False, NOW) == "cold"
    assert tier(NOW - timedelta(days=1), True, NOW) == "archived"


def test_rank_hot_seed_retained_and_cache(con, monkeypatch):
    monkeypatch.setattr(rk, "SEARCH_PAUSE", 0)
    fake = FakeSession()
    week = int((NOW - timedelta(days=3)).timestamp()) // 86400 * 86400
    fake.history_by_repo = {"new/rocket": [{"week": week, "total": 900, "days": [100, 150, 150, 150, 150, 100, 100]}],
                            "big/incumbent": [{"week": week, "total": 5, "days": [1, 1, 1, 1, 1, 0, 0]}],
                            "x/spiky": [{"week": week, "total": 400, "days": [0, 390, 10, 0, 0, 0, 0]}]}
    fake.search_items = [
        {"full_name": "big/incumbent", "stargazers_count": 50000, "language": "Python", "description": "old and stable", "topics": ["llm-inference"]},
        {"full_name": "new/rocket", "stargazers_count": 2000, "language": "Rust", "description": "fast new engine", "topics": ["llm-inference"]},
        {"full_name": "x/spiky", "stargazers_count": 3000, "language": "Python", "description": "hmm", "topics": ["llm-inference"]},
        {"full_name": "y/awesome-llm", "stargazers_count": 90000, "language": None, "description": "curated list", "topics": ["awesome-list"]},
        {"full_name": "z/llm-course", "stargazers_count": 80000, "language": None, "description": "Course to get into LLMs", "topics": ["llm-inference"]},
    ]
    areas = [Area("llm-inference", "serving", ["llm-inference"], seeds=["astral-sh/uv"])]
    client = Client(con, token="", session=fake, budget=100)
    summary = rk.rank_areas(con, client, areas, NOW, top_n=2, log=lambda s: None)
    rows = con.execute("SELECT repo_name, status, rank, stars_30d, burst FROM area_member ORDER BY rank NULLS LAST").fetchall()
    assert rows[0][:3] == ("new/rocket", "hot", 1) and rows[1][:3] == ("x/spiky", "hot", 2) and rows[1][4] is True
    assert ("astral-sh/uv", "seed", None) in [r[:3] for r in rows] and summary == {"llm-inference": 3}
    assert "big/incumbent" not in [r[0] for r in rows]          # many stars, no momentum
    assert rk.members(con, areas) == [("astral-sh/uv", "llm-inference"), ("new/rocket", "llm-inference"), ("x/spiky", "llm-inference")]

    # next day: rocket vanished from search; it stays as retained; velocity cache avoids re-measuring within 20 h
    fake.search_items = [s for s in fake.search_items if s["full_name"] != "new/rocket"]
    n_hist = len([u for _, u in fake.calls if "stargazers/history" in u])
    rk.rank_areas(con, client, areas, NOW + timedelta(hours=10), top_n=2, log=lambda s: None)
    assert len([u for _, u in fake.calls if "stargazers/history" in u]) == n_hist
    status = dict(con.execute("SELECT repo_name, status FROM area_member").fetchall())
    assert status["new/rocket"] == "retained" and status["x/spiky"] == "hot" and status["big/incumbent"] == "hot"
    assert len(rk.members(con, areas)) == 4


def test_seed_gets_language_and_description_from_ingest_state(con, monkeypatch):
    monkeypatch.setattr(rk, "SEARCH_PAUSE", 0)
    fake = FakeSession()
    fake.search_items = []                                   # seeds that search never returns
    st = {"repo_id": 42, "repo_name": "astral-sh/uv", "language": "Rust", "description": "An extremely fast Python package manager."}
    con.execute("INSERT INTO source_cursor VALUES ('gh_repo', 'astral-sh/uv', ?, 24, ?, ?, 'ok')", [json.dumps({"state": st}), NOW, NOW])
    areas = [Area("python-packaging", "", ["packaging"], seeds=["astral-sh/uv", "x/never-ingested"])]
    rk.rank_areas(con, Client(con, token="", session=fake, budget=100), areas, NOW, log=lambda s: None)
    rows = {r[0]: r[1:] for r in con.execute("SELECT repo_name, language, description FROM area_member").fetchall()}
    assert rows["astral-sh/uv"] == ("Rust", "An extremely fast Python package manager.")
    assert rows["x/never-ingested"] == (None, None)


def test_repo_filed_under_first_area(con, monkeypatch):
    monkeypatch.setattr(rk, "SEARCH_PAUSE", 0)
    fake = FakeSession()
    fake.search_items = [{"full_name": "new/rocket", "stargazers_count": 2000, "language": "Rust", "description": "", "topics": ["a"]}]
    areas = [Area("first", "", ["a"]), Area("second", "", ["a"])]
    rk.rank_areas(con, Client(con, token="", session=fake, budget=100), areas, NOW, top_n=5, log=lambda s: None)
    assert rk.members(con, areas) == [("new/rocket", "first")]


def test_rate_limit_waits_then_continues(con, monkeypatch):
    import corpus.client as cl
    slept = []
    monkeypatch.setattr(cl.time, "sleep", lambda s: slept.append(s))
    fake = FakeSession()
    fake.limit_once = True
    counts, _ = run_all(con, Client(con, token="", session=fake), UV, NOW, log=lambda s: None)
    assert counts["new"] == 3 and slept and slept[0] >= 5         # waited for the reset, then finished the job


def test_checks(con, monkeypatch):
    from corpus.checks import postcheck, preflight, record
    from corpus import db as dbmod
    fake = FakeSession()
    client = Client(con, token="t", session=fake)
    areas = [Area("ok", "", ["x"], seeds=["a/b"]), Area("bad", "", [], seeds=["not-a-repo"])]
    pf = {c.name: c for c in preflight(con, client, areas, dbmod.DB_PATH)}
    assert pf["config.topics"].ok is False and pf["config.seeds"].ok is False
    assert pf["api.github"].ok and pf["env.github_token"].ok and pf["db.schema"].ok

    run_all(con, client, UV, NOW, log=lambda s: None)
    con.execute("INSERT INTO area_member VALUES ('a', 'astral-sh/uv', 'hot', 1, 1, 1, false, NULL, NULL, ?, ?, ?)", [NOW, NOW, NOW])
    post = {c.name: c for c in postcheck(con, now=NOW + timedelta(hours=1), top_n=20)}
    assert all(c.ok for c in post.values() if c.severity == "error"), [c for c in post.values() if not c.ok]

    # plant violations: a second current version, a too-short text, a future event
    con.execute("INSERT INTO doc SELECT doc_id, doc_type, source, source_url, repo_id, repo_name, domain, title, 'tiny', lang, 4, "
                "? , ?, NULL, sha256('tiny'), NULL, meta FROM doc WHERE doc_id = 'gh_readme:42'", [NOW + timedelta(days=30), NOW + timedelta(seconds=1)])
    post = {c.name: c for c in postcheck(con, now=NOW + timedelta(hours=1), top_n=20)}
    assert not post["doc.one_current_version"].ok and not post["doc.min_length"].ok and not post["doc.no_future_timestamps"].ok
    assert record(con, "t1", list(post.values()), "postcheck") is False
    assert con.execute("SELECT count(*) FROM health_check WHERE NOT ok").fetchone()[0] >= 3


def test_selftest_offline(tmp_path, monkeypatch):
    from corpus.selftest import selftest
    import corpus.selftest as st_mod
    made = []
    real_mkdtemp = st_mod.tempfile.mkdtemp
    monkeypatch.setattr(st_mod.tempfile, "mkdtemp", lambda prefix="": made.append(real_mkdtemp(prefix=prefix, dir=tmp_path)) or made[-1])
    assert selftest("astral-sh/uv", session=FakeSession()) is True
    assert made and not os.path.exists(made[0])          # temp database deleted afterwards
    assert selftest("gone/repo", session=FakeSession()) is False


def test_publish_and_read_api(con, tmp_path):
    from corpus import api
    from corpus.publish import publish
    run_all(con, Client(con, token="", session=FakeSession()), UV, NOW, log=lambda s: None)
    con.execute("INSERT INTO area_member VALUES ('python-packaging', 'astral-sh/uv', 'hot', 1, 90000, 1114, false, 'Rust', 'd', ?, ?, ?)", [NOW, NOW, NOW])
    out = tmp_path / "pub"
    dash = publish(con, out)                          # the database stays open and locked, as under the daemon
    assert {p.name for p in out.iterdir()} == {"dashboard.json", "hot.json", "docs.jsonl", "docs.manifest.json", "docs"}
    assert api.version(data_dir=out)["n_docs"] == 3
    assert dash["metrics"]["docs"] == 3 and dash["metrics"]["hot"] == 1 and dash["hot"]["python-packaging"][0]["repo_name"] == "astral-sh/uv"
    assert {d["doc_type"] for d in dash["docs_by_type"]} == {"readme", "release_note", "hn_story"}
    assert dash["docs_per_day"][0]["n"] == 3 and dash["runs"] == []

    rows = api.docs(data_dir=out)
    assert {r["doc_type"] for r in rows} == {"readme", "release_note", "hn_story"} and isinstance(rows[0]["meta"], dict)
    assert [r["doc_id"] for r in api.docs(types=["readme"], data_dir=out)] == ["gh_readme:42"]
    assert api.docs(since="2030-01-01", data_dir=out) == []
    assert api.hot("python-packaging", data_dir=out)[0]["repo_name"] == "astral-sh/uv"
    assert len(api.hot(data_dir=out)) == 1


def test_drift_math():
    from corpus.metrics import entropy_norm, jsd, psi
    same = {"a": 0.5, "b": 0.5}
    assert jsd(same, same) == pytest.approx(0.0, abs=1e-9)
    assert jsd({"a": 1.0}, {"b": 1.0}) == pytest.approx(1.0, abs=1e-6)          # disjoint -> maximal
    assert 0.1 < jsd({"a": 0.5, "b": 0.5}, {"a": 0.9, "b": 0.1}) < 0.5
    assert psi(same, same) == pytest.approx(0.0, abs=1e-6)
    assert psi({"a": 0.9, "b": 0.1}, {"a": 0.5, "b": 0.5}) > 0.2                 # a real shift trips the PSI threshold
    assert entropy_norm({"a": 0.25, "b": 0.25, "c": 0.25, "d": 0.25}) == pytest.approx(1.0)
    assert entropy_norm({"a": 0.97, "b": 0.01, "c": 0.01, "d": 0.01}) < 0.2


def test_metrics_balance_and_drift(con):
    from corpus.metrics import compute
    run_all(con, Client(con, token="", session=FakeSession()), UV, NOW, log=lambda s: None)
    con.execute("INSERT INTO area_member VALUES ('python-packaging', 'astral-sh/uv', 'hot', 1, 90000, 1114, false, 'Rust', 'd', ?, ?, ?)", [NOW, NOW, NOW])
    m1 = {m.name: m for m in compute(con, "r1", NOW)}
    assert m1["coverage.readme_share"].value == 1.0 and m1["coverage.readme_share"].ok is True
    assert m1["balance.max_area_share"].value == 1.0 and m1["balance.max_area_share"].ok is False   # one area holds everything
    assert "drift.area_share_jsd" not in m1                                                           # no baseline yet
    # plant a second area with many docs: the area distribution shifts, drift metrics appear and fire
    for i in range(30):
        con.execute("INSERT INTO doc VALUES (?, 'readme', 'github', NULL, ?, ?, 'other-area', 't', ?, 'en', 100, ?, ?, NULL, ?, NULL, '{}')",
                    [f"gh_readme:{1000 + i}", 1000 + i, f"o/r{i}", "x" * 100, NOW, NOW + timedelta(hours=1), hashlib.sha256(("x" * 100).encode()).hexdigest()])
    m2 = {m.name: m for m in compute(con, "r2", NOW + timedelta(hours=2))}
    assert m2["drift.area_share_jsd"].value > 0.1 and m2["drift.area_share_jsd"].ok is False
    assert m2["balance.max_area_share"].value < 1.0
    assert con.execute("SELECT count(DISTINCT run_id) FROM metric").fetchone()[0] == 2
    assert con.execute("SELECT count(*) FROM distribution WHERE run_id = 'r2' AND dimension = 'area_share'").fetchone()[0] == 2


def test_contract_accepts_real_docs_and_rejects_bad_ones(con):
    from corpus.contract import validate
    run_all(con, Client(con, token="", session=FakeSession()), UV, NOW, log=lambda s: None)
    cur = con.execute("SELECT * FROM doc WHERE valid_to IS NULL")
    cols = [c[0] for c in cur.description]
    recs = [dict(zip(cols, r)) for r in cur.fetchall()]
    for r in recs:
        r["meta"] = json.loads(r["meta"])
        assert validate(r) is None, validate(r)
    bad = dict(recs[0])
    bad["content_hash"] = "0" * 64
    assert "content_hash" in validate(bad)
    bad = dict(recs[0])
    bad["text"] = "short"
    bad["n_chars"] = 5
    assert validate(bad) is not None
    bad = dict(recs[0])
    bad["doc_id"] = "weird:1"
    assert "doc_id" in validate(bad)


def test_data_version_is_content_based(con, tmp_path):
    from corpus.versioning import compute_version, record_version
    run_all(con, Client(con, token="", session=FakeSession()), UV, NOW, log=lambda s: None)
    v1 = compute_version(con)
    assert len(v1["version"]) == 16 and v1["n_docs"] == 3
    assert compute_version(con)["version"] == v1["version"]                      # deterministic
    record_version(con, v1, tmp_path, NOW)
    assert (tmp_path / "versions" / f"{v1['version']}.json").exists()
    con.execute("INSERT INTO doc VALUES ('hn_story:999', 'hn_story', 'hn', NULL, 42, 'astral-sh/uv', 'python-packaging', 't', ?, 'en', 100, ?, ?, NULL, ?, NULL, '{}')",
                ["y" * 100, NOW, NOW, hashlib.sha256(("y" * 100).encode()).hexdigest()])
    assert compute_version(con)["version"] != v1["version"]                      # any change -> new version


def test_pin_with_dvc_runs_the_lecture_flow(tmp_path, monkeypatch):
    from corpus import versioning
    from types import SimpleNamespace
    (tmp_path / ".dvc").mkdir()
    (tmp_path / "data" / "docs").mkdir(parents=True)
    for f in ("hot.json", "docs.manifest.json"):
        (tmp_path / "data" / f).write_text("x", encoding="utf-8")
    import shutil
    monkeypatch.setattr(shutil, "which", lambda name: f"/usr/bin/{name}")
    calls = []
    fake_run = lambda cmd: (calls.append(cmd), SimpleNamespace(returncode=0, stdout="", stderr=""))[1]  # noqa: E731
    res = versioning.pin_with_dvc(tmp_path, "abc123", run=fake_run)
    assert res["status"] == "ok" and [c[:2] for c in calls] == [["dvc", "add"], ["dvc", "push"], ["git", "add"], ["git", "commit"], ["git", "tag"]]
    assert calls[0][2:] == ["data/docs", "data/hot.json", "data/docs.manifest.json"] and calls[-1][2:4] == ["-a", "corpus_abc123"]
    # dvc push names its targets (a bare push finds nothing under the git-ignored data/), git add only existing files
    assert calls[1][2:] == ["data/docs.dvc", "data/hot.json.dvc", "data/docs.manifest.json.dvc"]
    assert "data/.gitignore" not in calls[2]
    # a second run on unchanged data: git says nothing to commit, which is fine
    fake_run2 = lambda cmd: SimpleNamespace(returncode=1 if cmd[:2] == ["git", "commit"] else 0, stdout="nothing to commit", stderr="")  # noqa: E731
    assert versioning.pin_with_dvc(tmp_path, "abc123", run=fake_run2)["status"] == "ok"
    # not initialised -> skipped with a reason, never an exception
    (tmp_path / ".dvc").rmdir()
    assert versioning.pin_with_dvc(tmp_path, "abc123", run=fake_run)["status"] == "skipped"


def test_process_recleans_validates_and_versions(con, tmp_path, monkeypatch):
    from corpus import stages
    run_all(con, Client(con, token="", session=FakeSession()), UV, NOW, log=lambda s: None)
    con.execute("INSERT INTO area_member VALUES ('python-packaging', 'astral-sh/uv', 'hot', 1, 90000, 1114, false, 'Rust', 'd', ?, ?, ?)", [NOW, NOW, NOW])
    res = stages.process(con, "p1", tmp_path, NOW + timedelta(hours=1))
    assert res["changed"] == 0 and res["unchanged"] == 3 and res["contract_invalid"] == 0 and len(res["version"]) == 16
    # a new cleaning rule (here: drop a word) must produce new versions without touching the network
    monkeypatch.setattr(stages, "clean_md", lambda t: t.replace("Install", "Setup"))
    res2 = stages.process(con, "p2", tmp_path, NOW + timedelta(hours=2))
    assert res2["changed"] == 1 and res2["version"] != res["version"]
    assert con.execute("SELECT count(*) FROM doc WHERE doc_id = 'gh_readme:42'").fetchone()[0] == 2
    assert con.execute("SELECT count(*) FROM data_version").fetchone()[0] == 2


def test_publish_excludes_contract_failures(con, tmp_path):
    from corpus.publish import publish
    run_all(con, Client(con, token="", session=FakeSession()), UV, NOW, log=lambda s: None)
    con.execute("UPDATE doc SET content_hash = repeat('0', 64) WHERE doc_id = 'gh_readme:42'")   # corrupt one record
    dash = publish(con, tmp_path)
    assert dash["metrics"]["contract_invalid"] == 1
    manifest = json.loads((tmp_path / "docs.manifest.json").read_text(encoding="utf-8"))
    assert manifest["n_docs"] == 2 and manifest["contract_invalid"] == 1 and len(manifest["docs_jsonl_sha256"]) == 64
    assert sum(1 for _ in open(tmp_path / "docs.jsonl", encoding="utf-8")) == 2


def test_daily_ledger_is_append_only_and_rebuilds_current_state(con, tmp_path):
    """The DVC-tracked layout: one file per day, never rewritten once the day is over, current = fold of all days."""
    import gzip
    from corpus import api
    from corpus.publish import publish
    fake = FakeSession()
    day1 = datetime(2026, 10, 16, 12, 0, 0)
    run_all(con, Client(con, token="", session=fake), UV, day1, log=lambda s: None)
    publish(con, tmp_path)
    f1 = tmp_path / "docs" / "2026-10-16.jsonl.gz"
    assert f1.exists() and sum(1 for _ in gzip.open(f1, "rt", encoding="utf-8")) == 3
    bytes_day1 = f1.read_bytes()
    assert publish(con, tmp_path) and f1.read_bytes() == bytes_day1          # republishing unchanged data: identical bytes

    # day 3: the README changes (new version + tombstone of the old one), one story is dropped
    fake.head_oid, fake.readme = "eee555", README + "\n## Changed\n\nnew section\n"
    day3 = datetime(2026, 10, 18, 9, 0, 0)
    run_all(con, Client(con, token="", session=fake), UV, day3, log=lambda s: None)
    con.execute("UPDATE doc SET valid_to = ? WHERE doc_id = 'hn_story:101' AND valid_to IS NULL", [day3])
    publish(con, tmp_path)
    assert f1.read_bytes() == bytes_day1                                      # the old day's file did not change
    events = [json.loads(line) for line in gzip.open(tmp_path / "docs" / "2026-10-18.jsonl.gz", "rt", encoding="utf-8")]
    kinds = [("tomb" if e.get("tombstone") else "doc", e["doc_id"]) for e in events]
    assert ("doc", "gh_readme:42") in kinds and ("tomb", "gh_readme:42") in kinds and ("tomb", "hn_story:101") in kinds

    current = {d["doc_id"]: d for d in api.docs(data_dir=tmp_path)}
    assert set(current) == {"gh_readme:42", "gh_release:42:0.9.0"} and "Changed" in current["gh_readme:42"]["text"]
    flat = {json.loads(line)["doc_id"] for line in open(tmp_path / "docs.jsonl", encoding="utf-8")}
    assert flat == set(current)                                               # ledger fold == flat current file
    assert [d["doc_id"] for d in api.docs(since="2026-10-17", data_dir=tmp_path)] == ["gh_readme:42"]
    manifest = api.version(data_dir=tmp_path)
    assert set(manifest["files"]) == {"2026-10-16", "2026-10-18"} and manifest["files"]["2026-10-18"]["n_rows"] == 3


from hypothesis import given, settings, strategies as st  # noqa: E402


@settings(max_examples=200, deadline=None)
@given(st.text(min_size=0, max_size=400))
def test_clean_md_is_idempotent_and_leaves_no_html(text):
    from corpus.clean import clean_md, has_html_residue
    once = clean_md(text)
    assert clean_md(once) == once                       # cleaning twice changes nothing
    assert not has_html_residue(once)                   # no complete tag or comment survives


def test_residue_definition_matches_cleaner():
    from corpus.clean import clean_md, has_html_residue
    assert has_html_residue('<img src="a" alt="x > y">') and has_html_residue("<!-- note -->")
    assert not has_html_residue("`<imgui_internal.h>` and `<!--` as a marker")     # content, not residue
    assert "<img" not in clean_md('see <img src="a" alt="x > y"> here')              # '>' inside a quoted attribute
    assert "<img" not in clean_md("<i<img x>mg y>")                                  # removing one tag exposed another


def test_daemon_runs_sleeps_and_survives_failures(monkeypatch):
    from corpus import __main__ as cli
    events = []

    def fake_cycle(_args):
        events.append("run")
        if len(events) == 1:
            raise RuntimeError("API down")
        return True

    monkeypatch.setattr(cli, "cycle", fake_cycle)
    monkeypatch.setattr(cli.time, "sleep", lambda s: events.append(("sleep", s)))
    assert cli.main(["daemon", "--interval-hours", "6", "--max-runs", "3"]) == 0
    assert events.count("run") == 3
    sleeps = [e[1] for e in events if isinstance(e, tuple)]
    assert len(sleeps) == 2 and all(6 * 3600 - 5 <= s <= 6 * 3600 for s in sleeps)


def test_short_text_is_dropped():
    assert make_doc("x", "readme", "github", None, None, "t", "# tiny\n", None) is None


def test_metrics_db_export(con, tmp_path):
    from corpus import metrics_db
    now = datetime(2026, 10, 20, 12, 0)
    st = {"repo_id": 42, "repo_name": "astral-sh/uv", "domain": "python-packaging", "language": "Rust",
          "stars": 1000, "archived": False, "pushed_at": "2026-10-19 10:00:00"}
    con.execute("INSERT INTO source_cursor VALUES ('gh_repo', 'astral-sh/uv', ?, 24, ?, ?, 'ok')",
                [json.dumps({"state": st}), now, now + timedelta(hours=24)])
    con.execute("INSERT INTO area_member VALUES ('python-packaging', 'astral-sh/uv', 'hot', 1, 1000, 300, false, 'Rust', 'uv', ?, ?, ?)",
                [now, now, now])
    for day, stars in ((16, 700), (18, 900), (19, 1000)):
        payload = {"data": {"r0": {"databaseId": 42, "nameWithOwner": "astral-sh/uv", "stargazerCount": stars,
                                   "isArchived": False, "pushedAt": "2026-10-19T10:00:00Z"}}}
        con.execute("INSERT INTO raw_fetch VALUES (?, 'github', 'https://api.github.com/graphql', 200, NULL, ?, ?)",
                    [f"f{day}", datetime(2026, 10, day, 8, 0), json.dumps(payload)])
    con.execute("INSERT INTO doc (doc_id, doc_type, source, source_url, repo_id, repo_name, domain, title, text, lang, n_chars, "
                "event_time, valid_from, valid_to, content_hash, fetch_id, meta) VALUES "
                "('gh_release:42:v1', 'release_note', 'github', 'u', 42, 'astral-sh/uv', 'python-packaging', 'v1', 'notes', 'en', 5, "
                "'2026-10-18 09:00:00', ?, NULL, 'h1', NULL, '{}'), "
                "('hn_story:777', 'hn_story', 'hn', 'https://news.ycombinator.com/item?id=777', 42, 'astral-sh/uv', 'python-packaging', "
                "'uv on HN', 'thread', 'en', 6, '2026-10-17 09:00:00', ?, NULL, 'h2', NULL, '{\"points\": 120, \"num_comments\": 30}')",
                [now, now])
    out = tmp_path / "fomo.duckdb"
    counts = metrics_db.build(con, out, now=now)
    assert counts == {"repos": 1, "snapshots": 3, "releases": 1, "hn_stories": 1, "trends": 1}
    m = __import__("duckdb").connect(str(out), read_only=True)
    assert m.execute("SELECT repo_name, domain, stars_total FROM repos").fetchone() == ("astral-sh/uv", "python-packaging", 1000)
    rows = m.execute("SELECT date, stars_new, releases FROM repo_daily_metrics ORDER BY date").fetchall()
    assert [(str(d), s, r) for d, s, r in rows] == [("2026-10-16", 0, 0), ("2026-10-18", 200, 1), ("2026-10-19", 100, 0), ("2026-10-20", 0, 0)]  # 10-17 has no snapshot or event: no row
    assert m.execute("SELECT rank, stars_30d, language, description FROM repo_trends").fetchone() == (1, 300, "Rust", "uv")
    assert m.execute("SELECT story_id, score FROM hn_stories").fetchone() == (777, 120)
    assert m.execute("SELECT count(*) FROM data_breaks").fetchone()[0] == 2
    m.close()


def test_stars_daily_null_after_long_gap():
    import duckdb
    from corpus.metrics_db import SCHEMA
    m = duckdb.connect()
    m.execute(SCHEMA)
    m.execute("INSERT INTO repo_snapshots (repo_id, fetched_at, stars_total, forks_total) VALUES "
              "(1, '2026-10-16 08:00', 700, 1), (1, '2026-10-18 08:00', 900, 2), (1, '2026-12-13 08:00', 3000, 9)")
    rows = m.execute("SELECT CAST(date AS VARCHAR), stars_new, forks_new FROM repo_stars_daily ORDER BY date").fetchall()
    assert rows == [("2026-10-16", None, None), ("2026-10-18", 200, 1), ("2026-12-13", None, None)]   # 56-day gap: not one day's


def test_trend_rows_follow_renames_and_drop_reused_names():
    from corpus.metrics_db import trend_rows_for
    t0, t1 = datetime(2026, 10, 20), datetime(2026, 12, 13)
    states = {1: {"repo_name": "newowner/tool", "stars": 72000},     # renamed from oldowner/tool
              2: {"repo_name": "someone/model", "stars": 198},        # a new repo under a name whose project moved away
              3: {"repo_name": "a/hot", "stars": 5000}}
    scopes = {"oldowner/tool": 1, "someone/model": 2, "a/hot": 3}
    members = {"oldowner/tool": [("oldowner/tool", "agents", "retained", None, 70000, 900, False, t0, t0, "Go", "d")],
               "someone/model": [("someone/model", "audio", "retained", None, 63527, 1639, False, t0, t0, None, None)],
               "a/hot": [("a/hot", "agents", "hot", 1, 5000, 800, False, t0, t1, "Rust", "x")]}
    rows = trend_rows_for(states, scopes, members)
    assert [(r[0], r[2], r[9]) for r in rows] == [(1, "retained", t0), (3, "hot", t1)]   # measured_at = last_hot_at
    members["newowner/tool"] = [("newowner/tool", "agents", "hot", 2, 72000, 2000, False, t0, t1, "Go", "d")]
    rows = trend_rows_for(states, scopes, members)              # old and new name in one area: today's hot row wins
    assert [(r[0], r[2], r[3]) for r in rows if r[0] == 1] == [(1, "hot", 2)]


def test_hot_list_skips_sensitive_repos(con, monkeypatch):
    monkeypatch.setattr(rk, "SEARCH_PAUSE", 0)
    fake = FakeSession()
    fake.search_items = [
        {"full_name": "x/qwen-nsfw-pose-skill", "stargazers_count": 900, "language": None, "description": "poses", "topics": ["a", "b"]},
        {"full_name": "y/media-studio", "stargazers_count": 900, "language": None, "description": "Uncensored image generation", "topics": ["a", "b"]},
        {"full_name": "z/fine-tool", "stargazers_count": 900, "language": "Go", "description": "a tool", "topics": ["a", "b"]},
    ]
    cands = rk._search_candidates(Client(con, token="", session=fake, budget=100), Area("t", "", ["a", "b"]), NOW)
    assert sorted(cands) == ["z/fine-tool"]


def test_hot_list_sensitive_words_are_the_agents_content_filter():
    """The corpus cannot import the agent, so rank.py copies SENSITIVE; a change on one side only would let the
    hot list show what the agent withholds."""
    import importlib.util
    from pathlib import Path
    path = Path(__file__).resolve().parents[2] / "agent" / "agent" / "content_filter.py"
    if not path.is_file():
        pytest.skip("src/agent is not available next to src/corpus")
    spec = importlib.util.spec_from_file_location("agent_content_filter", path)
    agent = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(agent)
    assert (rk.SENSITIVE.pattern, rk.SENSITIVE.flags) == (agent.SENSITIVE.pattern, agent.SENSITIVE.flags)


def test_keyword_search_catches_repos_without_topics(con, monkeypatch):
    monkeypatch.setattr(rk, "SEARCH_PAUSE", 0)
    fake = FakeSession()
    fake.search_items = []                                   # topic search finds nothing
    fake.keyword_items = [
        {"full_name": "Genesis-Embodied-AI/genesis-world", "stargazers_count": 30000, "language": "Python",
         "description": "Simulation platform for general-purpose robotics & embodied AI learning.", "topics": []},
        {"full_name": "x/unrelated", "stargazers_count": 9000, "language": "Go", "description": "a web server", "topics": []},
    ]
    areas = [Area("rl-embodied", "", ["embodied-ai", "robot-learning"], keywords=["embodied ai"])]
    cands = rk._search_candidates(Client(con, token="", session=fake, budget=100), areas[0], NOW)
    assert "Genesis-Embodied-AI/genesis-world" in cands and "x/unrelated" not in cands
    assert '"embodied ai" in:name,description' in " ".join(fake.queries)

