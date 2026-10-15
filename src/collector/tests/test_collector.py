"""Offline tests: a fake GitHub API drives the collector against a temp DuckDB."""
from datetime import datetime, timedelta, timezone

import pytest

from collector import db
from collector.config import Domain
from collector.github import GitHub, collect_repo
from collector.pypi import link_package
from collector.scheduler import plan


class FakeResp:
    def __init__(self, data, links=None):
        self._data, self.headers, self.status_code = data, {"X-RateLimit-Remaining": "4999"}, 200
        self.links = links or {}

    def json(self):
        return self._data

    def raise_for_status(self):
        pass


class FakeSession:
    """Serves /repos/{name} and /repos/{name}/events from in-memory state.

    Like GitHub, events are paginated first and `hidden` ones filtered out afterwards
    (so pages can be short), and there is no rel="next" past 300 events.
    """

    def __init__(self):
        self.headers, self.stars, self.events, self.hidden = {}, 100, [], set()

    def get(self, url, params=None, timeout=None):
        params = params or {}
        if url.endswith("/events"):
            page, per = params.get("page", 1), params.get("per_page", 100)
            chunk = [e for e in self.events[(page - 1) * per: page * per] if e["id"] not in self.hidden]
            more = page * per < min(len(self.events), 300)
            return FakeResp(chunk, {"next": {"url": f"{url}?page={page + 1}"}} if more else {})
        return FakeResp({
            "id": 42, "full_name": "astral-sh/uv", "language": "Rust",
            "created_at": "2023-10-01T00:00:00Z", "stargazers_count": self.stars,
            "forks_count": 10, "open_issues_count": 5, "archived": False,
            "pushed_at": "2026-10-14T12:00:00Z"})


def ev(i, typ="PushEvent", day="2026-10-14", **payload):
    return {"id": str(i), "type": typ, "created_at": f"{day}T10:00:00Z", "payload": payload}


@pytest.fixture
def con(tmp_path):
    c = db.connect(tmp_path / "t.duckdb")
    yield c
    c.close()


def test_snapshot_events_and_log(con):
    fake = FakeSession()
    fake.events = [ev(3, "PullRequestEvent", action="closed", pull_request={"merged": True}),
                   ev(2), ev(1, "ReleaseEvent", action="published")]
    gh = GitHub(token="", session=fake)

    log1 = collect_repo(con, gh, "astral-sh/uv", "python-packaging", "r1")
    assert log1["error"] is None and log1["new_events"] == 3 and not log1["gap_detected"]

    # second poll: 2 new events + stars moved
    fake.events = [ev(5), ev(4)] + fake.events
    fake.stars = 130
    log2 = collect_repo(con, gh, "astral-sh/uv", "python-packaging", "r2")
    assert log2["new_events"] == 2 and log2["changed"] and log2["stars_before"] == 100

    act = con.execute("SELECT pushes, prs_merged, releases FROM repo_activity_daily").fetchone()
    assert act == (3, 1, 1)
    assert con.execute("SELECT count(*) FROM ingestion_log").fetchone()[0] == 2
    assert con.execute("SELECT stars_total FROM repos").fetchone()[0] == 130


def test_gap_detected_when_all_pages_unseen(con):
    fake = FakeSession()
    fake.events = [ev(i) for i in range(1000, 1010)]
    gh = GitHub(token="", session=fake)
    collect_repo(con, gh, "astral-sh/uv", "python-packaging", "r1")
    # 400 brand-new events arrive: more than the 3x100 the API will show
    fake.events = [ev(i) for i in range(5000, 4600, -1)] + fake.events
    log = collect_repo(con, gh, "astral-sh/uv", "python-packaging", "r2")
    assert log["gap_detected"] and log["new_events"] == 300


def test_short_page_is_not_the_last_page(con):
    fake = FakeSession()
    fake.events = [ev(i) for i in range(150, 0, -1)]
    fake.hidden = {"150"}  # page 1 comes back with 99 events but still has rel="next"
    log = collect_repo(con, GitHub(token="", session=fake), "astral-sh/uv", "python-packaging", "r1")
    assert log["new_events"] == 149 and not log["gap_detected"]


def test_prs_merged_old_and_new_payloads(con):
    # Current payloads drop pull_request.merged and send merges as action="merged";
    # older ones sent action="closed" with merged=true.
    fake = FakeSession()
    fake.events = [ev(4, "PullRequestEvent", action="merged", pull_request={"id": 1}),
                   ev(3, "PullRequestEvent", action="closed", pull_request={"id": 1}),
                   ev(2, "PullRequestEvent", action="closed", pull_request={"merged": True}),
                   ev(1, "PullRequestEvent", action="closed", pull_request={"merged": False})]
    collect_repo(con, GitHub(token="", session=fake), "astral-sh/uv", "python-packaging", "r1")
    assert con.execute("SELECT prs_merged FROM repo_activity_daily").fetchone()[0] == 2


def test_renamed_repo_keeps_schedule_and_package_link(con):
    # domains.yaml still has the old name; the API redirects to astral-sh/uv
    domains = [Domain("python-packaging", ["old-owner/uv"])]
    fake = FakeSession()
    fake.events = [ev(1)]
    collect_repo(con, GitHub(token="", session=fake), "old-owner/uv", "python-packaging", "r1")
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    assert plan(con, domains, 100, now=now) == []  # just fetched -> not due, not "new" again
    assert link_package(con, "uv", "old-owner/uv")


def test_stars_daily_delta(con):
    con.execute("INSERT INTO repo_meta VALUES (1, 'a/b', 'd', NULL, NULL, NULL)")
    for day, stars in [("2026-10-01", 10), ("2026-10-02", 15), ("2026-10-02", 18), ("2026-10-03", 20)]:
        con.execute("INSERT INTO repo_snapshots VALUES (1, CAST(? AS TIMESTAMP) + INTERVAL (?) SECOND, ?, 0, 0, false, NULL)",
                    [day, stars, stars])
    rows = con.execute("SELECT date::VARCHAR, stars_new FROM repo_daily_metrics ORDER BY date").fetchall()
    assert rows == [("2026-10-01", 0), ("2026-10-02", 8), ("2026-10-03", 2)]


def test_scheduler_tiers(con):
    domains = [Domain("python-packaging", ["astral-sh/uv", "pypa/pip"])]
    jobs = plan(con, domains, budget=100)
    assert {j.tier for j in jobs} == {"new"}

    fake = FakeSession()
    fake.events = [ev(1), ev(2)]
    collect_repo(con, GitHub(token="", session=fake), "astral-sh/uv", "python-packaging", "r1")
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    # just fetched, first fetch had new events -> "warm" (6h) -> not due yet
    assert [j.full_name for j in plan(con, domains, 100, now=now)] == ["pypa/pip"]
    due = plan(con, domains, 100, now=now + timedelta(hours=7))
    assert {j.full_name: j.tier for j in due}["astral-sh/uv"] == "warm"
    # budget of 2 calls -> only one repo
    assert len(plan(con, domains, 2, now=now + timedelta(hours=7))) == 1
