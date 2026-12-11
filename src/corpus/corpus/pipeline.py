"""One run: refresh every repo's state in a few GraphQL calls, then each source that is due."""
from __future__ import annotations

from datetime import datetime

from .client import BudgetExhausted, Client
from .scheduler import is_due
from .sources.hn import collect_hn
from .sources.readme import collect_readme, readme_due
from .sources.release import collect_releases, releases_due
from .sources.repo import RepoState, refresh_repos
from .store import Counts

SOURCES = {
    "readme": (readme_due, collect_readme),
    "release": (releases_due, collect_releases),
    "hn": (lambda con, repo, now: is_due(con, "hn", repo.repo_name.lower(), now), collect_hn),
}


def run_repo(con, client: Client, repo: RepoState | None, now: datetime,
             sources: tuple[str, ...] = tuple(SOURCES), force: bool = False) -> tuple[Counts, dict[str, str]]:
    """Returns (doc counts, {source: status}). status: ok | skipped | gone | error:<msg>."""
    counts, status = Counts(), {}
    if repo is None:
        return counts, {"repo": "gone"}
    for key in sources:
        due, fn = SOURCES[key]
        if not force and not due(con, repo, now):
            status[key] = "skipped"
            continue
        try:
            counts.merge(fn(con, client, repo, now))
            status[key] = "ok"
        except BudgetExhausted:
            raise
        except Exception as e:  # noqa: BLE001 - keep the run going; the error is logged per source
            status[key] = f"error:{e!r}"[:200]
    return counts, status


def run_all(con, client: Client, names: list[tuple[str, str]], now: datetime,
            sources: tuple[str, ...] = tuple(SOURCES), force: bool = False, log=print, on_progress=None):
    """Refresh every (name, domain) pair. Returns (total counts, repos visited). on_progress(visited) after each repo."""
    states = refresh_repos(con, client, names, now)
    total, visited = Counts(), 0
    for name, _ in names:
        counts, status = run_repo(con, client, states.get(name.lower()), now, sources, force)
        visited += 1
        total.merge(counts)
        log(f"  {name:<40} +{counts['new']} ~{counts['changed']} ={counts['unchanged']}  "
            + " ".join(f"{k}:{v}" for k, v in status.items()))
        if on_progress:
            on_progress(visited)
    return total, visited
