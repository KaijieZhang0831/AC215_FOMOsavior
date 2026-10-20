# collector

Collects the **numbers** the agent's SQL runs on: for every repository in `config/domains.yaml` it fetches the
current state (stars, forks, open issues, archived, last push), the latest events (pushes, merged PRs, releases),
Hacker News stories that link to the repository and daily PyPI downloads, and writes them to `data/fomo.duckdb`.
In the course template's terms this is a **data-collector**; the texts (README, release notes, HN threads) are
collected by the sibling service [`src/corpus`](../corpus/README.md).

## Run it

From the repo root, with `GITHUB_TOKEN` in `.env` (without it: 60 unauthenticated requests per hour):

```bash
docker compose run --rm collector run           # refresh what is due (the scheduler decides)
docker compose run --rm collector run --all     # refresh every repo regardless of schedule
docker compose run --rm collector status        # row counts per table and the time of the last fetch
docker compose run --rm collector init          # create or upgrade the schema only
```

It is a run-to-completion job: start, fetch, write, exit. DuckDB allows one writer, so the collector must not
run at the same moment as another writer of `fomo.duckdb` (the agent only reads).

| Variable | Default | Meaning |
|---|---|---|
| `FOMO_DB_PATH` | `data/fomo.duckdb` | the database file |
| `FOMO_DOMAINS` | `config/domains.yaml` | curated domains: repositories and their PyPI packages |
| `GITHUB_TOKEN` | – | GitHub REST API token (read-only public access is enough) |
| `MAX_API_CALLS_PER_RUN` | `500` | budget per run; about 2 calls per repository |

## How it works

- **Scheduler** (`scheduler.py`): each repository gets a tier from its last fetch, and the tier sets how long to
  wait before the next one: `new` now, `hot` 1 h (a gap was detected or ≥ 50 new events), `warm` 6 h (something
  changed), `cold` 24 h (nothing changed), `archived` 168 h. Due repositories are sorted by overdue ratio and cut
  to the budget. Every fetch is logged in `ingestion_log`, the future training data for a learned scheduler.
- **GitHub** (`github.py`): one call for the repository state, then event pages until a known event is reached
  (at most 3 pages of 100: the API only returns the latest 300 events; `gap_detected` records when more happened).
- **Hacker News** (`hn.py`): Algolia search for stories whose URL is exactly the repository, last 365 days.
- **PyPI** (`pypi.py`): pypistats daily downloads without mirrors (about 180 days of history).
- **Schema** (`schema.sql`): raw tables (`repo_meta`, `repo_snapshots`, `repo_events`, `hn_stories`, `packages`,
  `pypi_daily_downloads`, `ingestion_log`, `data_breaks`) and the **semantic-layer views** the agent is allowed
  to query: `repos`, `repo_daily_metrics`, `hn_stories`, `packages`, `pypi_daily_downloads`, `deps_dependents`,
  `data_breaks`. Repositories are keyed by GitHub's numeric id, so renames do not split history.
- **Data breaks**: `data_breaks` seeds two known measurement changes (PyPI 2026-08-24, GH Archive 2025-05-23);
  the agent refuses or caveats comparisons across them.

## Interfaces

- In: `config/domains.yaml` (`domains.<name>.repos`, `.packages`), the three public APIs above.
- Out: `data/fomo.duckdb`. Readers use the views only; the agent opens the file read-only with external
  access disabled (`src/agent/agent/sqlguard.py`). The 63-area project lists of the corpus can be exported in
  this file's format with `docker compose run --rm corpus export-areas --out config/domains.generated.yaml`.

## Tests

```bash
cd src/collector && uv run pytest -q tests     # 7 tests: fake GitHub API, temp DuckDB, scheduler tiers, renames
```

Known limitations: very active repositories can lose events between polls (the scheduler then polls them more
often); HN matching only catches stories that link directly to the GitHub repository.
