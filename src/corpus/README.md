# corpus

Follows the hot open-source projects in each area and keeps the texts about them — README, release notes,
Hacker News threads — as cleaned, versioned documents in DuckDB. This is the RAG layer's input; chunking
and embeddings happen downstream. Design notes and sources: [RESEARCH.md](RESEARCH.md).

In the course template's terms this service is the **data-collector** (stages `select`, `ingest`) and the
**data-processor** (stages `process`, `publish`) in one image. Evidence of a complete run on a small sample
input, with logs and output artifacts: [examples/](examples/README.md).

## Use it

Once: `cp .env.example .env` and put `GITHUB_TOKEN` in it (or in `secrets/github_token`). Needs Docker.

| you want | command | result |
|---|---|---|
| 1. auto-update, hands off | `./scripts/corpus_up.sh` | daemon: select projects, fetch, clean, store, check — now and every 24 h, survives reboots. Also starts the dashboard. Logs: `data/logs/corpus.log` |
| 2. the data, for RAG | `./scripts/corpus_export.sh [since-date]` | `data/docs.jsonl`, one cleaned document per line (full, or only changes since a date). Python: `from corpus.api import docs, hot` |
| 3. the dashboard | `./scripts/corpus_dashboard.sh` | http://localhost:8501, one read-only page |

Stop: `./scripts/corpus_down.sh`. Windows: `.\scripts\corpus_up.ps1`. `data/corpus.duckdb` is the writer's; readers use `docs.jsonl`.

One full pass with one container per stage (select → ingest → process → publish → verify), exit code = verify:

```bash
docker compose --env-file .env -f src/corpus/docker-compose.yml --profile pipeline up --abort-on-container-exit --exit-code-from verify
```

With [just](https://github.com/casey/just) installed, `cd src/corpus && just` lists the same things as recipes
(`just run`, `just test`, `just test-live`, `just metrics`, `just snapshot`, `just dvc-snapshot`, `just export`).

## How it works

```mermaid
flowchart LR
    A[config/areas.yaml<br/>63 areas, named by people] --> R
    subgraph cycle every 24 h
        P[preflight<br/>config · token · API · quota · disk] --> R[rank<br/>GitHub search by topic<br/>top 20 by stars gained in 30 d]
        R --> F[fetch<br/>README · releases · HN<br/>only what changed]
        F --> C[clean + version<br/>same text = no-op<br/>changed = new row]
        C --> K[postcheck<br/>14 invariants]
    end
    C --> DB[(data/corpus.duckdb)]
    DB --> E[export → docs.jsonl<br/>for the RAG layer]
    DB --> D[dashboard :8501]
    K --> DB
```

- **rank**: for each area, search repos carrying its topics (most starred overall + most starred created in
  180 d), drop forks / archived / courses / awesome-lists, rank by stars gained in the last 30 days, keep the
  top 20. Seeds always stay; anything hot in the last 365 days stays *retained*.
- **fetch**: one GraphQL state check for all projects, then README only when the default branch moved,
  releases when a new tag appears or the project's own cadence is due, HN threads re-fetched for a week.
  Unchanged resources cost no quota (ETag 304).
- **process**: re-applies the cleaning rules to stored texts (a rule change becomes new document versions
  without touching the network), validates every document against the pydantic contract (`contract.py`),
  computes the pipeline metrics and stamps the **data version**: sha256 over the sorted
  (doc_id, content_hash) pairs of all current documents. Every stage logs the version it produced
  (`ingest_run.data_version`); every published file carries it.
- **publish** writes the documents as a **daily ledger**, `data/docs/<day>.jsonl.gz`: every document version
  first observed that day plus a tombstone for every version closed that day. A day's file never changes once
  the day is over (deterministic bytes), so DVC stores each day once and the archive grows only by each day's
  changes (first day ≈ 50 MB compressed, then a few MB per day). Current state = latest event per `doc_id`
  across the days; `corpus.api.docs()` does that fold, and `data/docs.jsonl` is the same current state in one
  plain file (rebuilt each publish, not DVC-tracked). With `CORPUS_DVC=1` the daemon ends every cycle with the
  lecture-11 flow — `dvc add data/docs hot.json manifest`, `dvc push`, `git commit`, `git tag corpus_<version>` —
  so each daily update is a retrievable dataset version (`git checkout corpus_<version> && dvc pull`).
  One-time setup: `just dvc-init gs://<bucket>/dvc` at the repo root plus a service-account key at
  `secrets/dvc-service-account.json`; `corpus pin` runs the same step by hand. Retention is two separate
  decisions: what the live corpus keeps, and which tags the archive keeps (`dvc gc --cloud --all-tags` after
  deleting old tags).
- **metrics** (`metric` table, one row per run, shown on the dashboard): coverage (README ≥ 90 %), balance
  across areas (no area above 20 % of the documents, normalized entropy ≥ 0.8), quality (contract failures = 0,
  HTML residue ≤ 0.1 %), freshness (95 % of projects checked within 48 h), selection (burst share ≤ 10 %),
  cost (points per new document), and **drift** against the previous run: Jensen–Shannon divergence of the
  area and type shares (warn > 0.1), population stability index of the length and star-velocity bins
  (warn > 0.2). The previous run's distributions are the baseline (`distribution` table).
- **check**: preflight fails the cycle fast; postcheck records every result in `health_check` and never
  stops the loop.

## What you get

| table | one row per |
|---|---|
| `area_member` | project in an area: `status` hot / seed / retained, `rank`, `stars_30d`, `burst`, `first_seen`, `last_hot_at` |
| `doc` | document version: `doc_id`, `doc_type` (readme / release_note / hn_story), `repo_id`, `repo_name`, `domain` (= area), `title`, `text`, `event_time` (when it happened), `valid_from` / `valid_to` (when we saw it / superseded), `content_hash`, `meta` |
| `ingest_run`, `health_check`, `source_cursor` | run log, check results, per-source refresh state |

`valid_to IS NULL` is the current version. Pull increments with `export --since <timestamp>`.

## Change what is followed

Edit `config/areas.yaml`: one line of description, 3–5 GitHub topics, optional seed repos. Restart the
daemon.

## Metrics database for the agent

Every `publish` (and `corpus export-metrics`) also writes **`data/fomo.duckdb`** from the tables above, with the
semantic-layer views the agent's SQL is written against (`metrics_schema.sql`): `repos` (latest state per repo),
`repo_daily_metrics` (stars_new per day from the daily state checks, releases per day from the release notes),
`repo_trends` (today's rank, stars_30d and burst per area), `hn_stories`, `data_breaks`; `export_meta` records the
corpus `data_version` it came from. Written to a temp file and swapped in atomically, so `agent-api` can keep
opening it read-only. Not collected yet, so empty or 0: PyPI downloads, forks, pushes and merged PRs.

## Test

```bash
cd src/corpus && uv run --group dev pytest --cov=corpus      # offline, seconds: 27 tests incl. a hypothesis property test (cleaning is idempotent), 83 % coverage
docker compose --env-file .env -f src/corpus/docker-compose.yml run --rm corpus selftest   # live, ~5 GitHub points: one real project into a temp DB, verify, delete
docker compose --env-file .env -f src/corpus/docker-compose.yml run --rm corpus check      # the invariants the daemon checks after every cycle
docker compose --env-file .env -f src/corpus/docker-compose.yml run --rm corpus metrics    # the quantitative metrics of the last process stage
```
