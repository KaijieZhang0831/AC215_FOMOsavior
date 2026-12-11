"""Repo state for every tracked repo in one GraphQL round trip per 100 repos.

Why GraphQL: the REST /repos ETag fingerprints the whole response, so star and issue counters
make every active repo a 200 (no free 304). A GraphQL query with 100 aliased repositories
costs ~1 point plus the topics connection, so ~170 repos are ~4 points per run.

The state carries the cheap change signals the sources key on: default-branch commit
(README), latest release tag (release notes). Keyed by the configured name; GitHub follows
renames, and the numeric id is what every document carries.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

import requests

from ..client import Client, parse_ts
from ..scheduler import save_cursor, tier
from ..store import RepoRef

BATCH = 25          # 100 is allowed, but with the topics connection GitHub often times out (502) above ~30
MIN_BATCH = 5

FRAGMENT = """
fragment F on Repository {
  databaseId nameWithOwner description homepageUrl isArchived isFork pushedAt stargazerCount
  primaryLanguage { name } licenseInfo { spdxId }
  repositoryTopics(first: 10) { nodes { topic { name } } }
  defaultBranchRef { target { oid } }
  latestRelease { tagName publishedAt }
}
"""


@dataclass
class RepoState:
    repo_id: int
    repo_name: str
    domain: str
    description: str | None = None
    homepage: str | None = None
    topics: list[str] = field(default_factory=list)
    language: str | None = None
    license: str | None = None
    stars: int | None = None
    archived: bool = False
    pushed_at: datetime | None = None
    head_oid: str | None = None
    latest_release_tag: str | None = None
    latest_release_at: datetime | None = None
    tier: str = "cold"

    @property
    def ref(self) -> RepoRef:
        return RepoRef(self.repo_id, self.repo_name, self.domain)


def _alias(i: int) -> str:
    return f"r{i}"


def refresh_repos(con, client: Client, names: list[tuple[str, str]], now: datetime) -> dict[str, RepoState | None]:
    """names = [(configured owner/name, domain)]. Returns {lower(name): RepoState or None if gone}."""
    out: dict[str, RepoState | None] = {}
    for start in range(0, len(names), BATCH):
        _refresh_chunk(con, client, names[start:start + BATCH], now, out)
    return out


def _refresh_chunk(con, client: Client, chunk: list[tuple[str, str]], now: datetime, out: dict) -> None:
    parts = []
    for i, (name, _) in enumerate(chunk):
        owner, repo = name.split("/", 1)
        parts.append(f'{_alias(i)}: repository(owner: "{owner}", name: "{repo}") {{ ...F }}')
    try:
        data = client.graphql("query { rateLimit { cost remaining } " + " ".join(parts) + " }" + FRAGMENT)
    except requests.HTTPError as e:
        if e.response is not None and e.response.status_code >= 500 and len(chunk) > MIN_BATCH:
            half = len(chunk) // 2            # still too slow for GitHub: split and try again
            _refresh_chunk(con, client, chunk[:half], now, out)
            _refresh_chunk(con, client, chunk[half:], now, out)
            return
        raise
    for i, (name, domain) in enumerate(chunk):
        node = data.get(_alias(i))
        scope = name.lower()
        if not node:
            save_cursor(con, "gh_repo", scope, {"gone": True}, "gone", 30 * 24, now)
            out[scope] = None
            continue
        rs = _from_node(node, domain, now)
        save_cursor(con, "gh_repo", scope, {"state": _to_state(rs)}, "ok", 0, now)
        out[scope] = rs


def _from_node(n: dict, domain: str, now: datetime) -> RepoState:
    rel = n.get("latestRelease") or {}
    rs = RepoState(
        repo_id=n["databaseId"], repo_name=n["nameWithOwner"], domain=domain,
        description=n.get("description"), homepage=n.get("homepageUrl") or None,
        topics=[t["topic"]["name"] for t in (n.get("repositoryTopics") or {}).get("nodes", []) if t.get("topic")],
        language=(n.get("primaryLanguage") or {}).get("name"), license=(n.get("licenseInfo") or {}).get("spdxId"),
        stars=n.get("stargazerCount"), archived=bool(n.get("isArchived")), pushed_at=parse_ts(n.get("pushedAt")),
        head_oid=((n.get("defaultBranchRef") or {}).get("target") or {}).get("oid"),
        latest_release_tag=rel.get("tagName"), latest_release_at=parse_ts(rel.get("publishedAt")),
    )
    rs.tier = tier(rs.pushed_at, rs.archived, now)
    return rs


def _to_state(rs: RepoState) -> dict:
    return {k: v for k, v in rs.__dict__.items() if k != "tier"}
