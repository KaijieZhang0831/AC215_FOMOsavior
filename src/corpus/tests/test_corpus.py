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
    from corpus.checks import Check, postcheck, preflight, record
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
    assert {p.name for p in out.iterdir()} == {"dashboard.json", "hot.json", "docs.jsonl"}
    assert dash["metrics"]["docs"] == 3 and dash["metrics"]["hot"] == 1 and dash["hot"]["python-packaging"][0]["repo_name"] == "astral-sh/uv"
    assert {d["doc_type"] for d in dash["docs_by_type"]} == {"readme", "release_note", "hn_story"}
    assert dash["docs_per_day"][0]["n"] == 3 and dash["runs"] == []

    rows = api.docs(data_dir=out)
    assert {r["doc_type"] for r in rows} == {"readme", "release_note", "hn_story"} and isinstance(rows[0]["meta"], dict)
    assert [r["doc_id"] for r in api.docs(types=["readme"], data_dir=out)] == ["gh_readme:42"]
    assert api.docs(since="2030-01-01", data_dir=out) == []
    assert api.hot("python-packaging", data_dir=out)[0]["repo_name"] == "astral-sh/uv"
    assert len(api.hot(data_dir=out)) == 1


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
