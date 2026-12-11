"""Synthetic DuckDB snapshot with the metrics schema the corpus exports, for tests and offline development.

  uv run --project src/agent python -m agent fake-db     # -> data/fake.duckdb (from the repo root)

7 repos (3 python-packaging, 4 rust-database, one archived), daily star snapshots,
push / merged-PR / release events, PyPI downloads and HN stories over 197 days, and the
corpus's ranking on the last day (repo_trends).
"""
from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import duckdb

# repo root/src/corpus/... when running from a checkout; pass --schema otherwise
SCHEMA = Path(__file__).resolve().parents[3] / "src/corpus/corpus/metrics_schema.sql"
REPOS = [(1, "astral-sh/uv", "python-packaging", "2023-10-01"),
         (2, "python-poetry/poetry", "python-packaging", "2018-02-28"),
         (3, "pdm-project/pdm", "python-packaging", "2019-12-27"),
         (10, "surrealdb/surrealdb", "rust-database", "2021-08-01"),
         (11, "tikv/tikv", "rust-database", "2016-01-01"),
         (12, "new/rustdb", "rust-database", "2026-03-01"),
         (13, "old/deaddb", "rust-database", "2019-01-01")]


def build_fake_db(path: Path | str, schema: Path | str = SCHEMA, end: date = date(2026, 10, 14),
                  days: int = 197) -> Path:
    """Write the synthetic snapshot to `path` (must not exist yet) and return the path."""
    path, schema = Path(path), Path(schema)
    if path.exists():
        raise FileExistsError(f"{path} already exists")
    if not schema.exists():
        raise FileNotFoundError(f"metrics schema not found at {schema}; pass --schema")
    path.parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(path))
    con.execute(schema.read_text())
    for rid, name, dom, created in REPOS:
        con.execute("INSERT INTO repo_meta VALUES (?, ?, ?, 'Rust', ?, now())", [rid, name, dom, created])
    start = end - timedelta(days=days - 1)
    for d in range(days):
        day = start + timedelta(days=d)
        for rid, *_ in REPOS:
            stars = 1000 * rid + d * (rid % 5 + 1)
            con.execute("INSERT INTO repo_snapshots VALUES (?, CAST(? AS TIMESTAMP) + INTERVAL 12 HOUR, ?, ?, 0, ?, NULL)",
                        [rid, day, stars, stars // 10, rid == 13])
            if rid != 13 and d % (rid % 3 + 1) == 0:
                con.execute("INSERT INTO repo_events VALUES (?, ?, 'PushEvent', NULL, NULL, ?)", [f"p{rid}-{d}", rid, day])
            if rid in (1, 2, 3) and d % 7 == rid:
                con.execute("INSERT INTO repo_events VALUES (?, ?, 'PullRequestEvent', 'closed', true, ?)", [f"m{rid}-{d}", rid, day])
            if rid in (1, 10) and d % 30 == 5:
                con.execute("INSERT INTO repo_events VALUES (?, ?, 'ReleaseEvent', 'published', NULL, ?)", [f"r{rid}-{d}", rid, day])
        for pkg, rid in [("uv", 1), ("poetry", 2), ("pdm", 3)]:
            con.execute("INSERT OR IGNORE INTO packages VALUES (?, ?)", [pkg, rid])
            con.execute("INSERT INTO pypi_daily_downloads VALUES (?, ?, ?)", [pkg, day, 10000 * rid + d])
    for sid, rid, score, day in [(100, 10, 250, "2026-09-20"), (101, 11, 80, "2026-10-01"),
                                 (102, 1, 500, "2026-08-01"), (103, 2, 120, "2026-09-01")]:
        con.execute("INSERT INTO hn_stories VALUES (?, ?, 't', 'u', ?, 10, ?, now())", [sid, rid, score, day])
    # the corpus's ranking: poetry and new/rustdb rank first in their areas, but pdm, a seed, gains the
    # most stars and has no rank (like llama.cpp); old/deaddb is retained with a stale stars_30d
    for rid, area, status, rank in [(2, "python-packaging", "hot", 1), (1, "python-packaging", "hot", 2),
                                    (3, "python-packaging", "seed", None), (12, "rust-database", "hot", 1),
                                    (11, "rust-database", "hot", 2), (10, "rust-database", "hot", 3),
                                    (13, "rust-database", "retained", None)]:
        stars_30d = 999 if status == "retained" else 30 * (rid % 5 + 1)
        con.execute("INSERT INTO repo_trend VALUES (?, ?, ?, ?, ?, ?, false, 'Rust', ?, ?)",
                    [rid, area, status, rank, 1000 * rid + (days - 1) * (rid % 5 + 1), stars_30d,
                     f"{dict((r, n) for r, n, _, _ in REPOS)[rid]} - a {area} project", end])
    con.close()
    return path
