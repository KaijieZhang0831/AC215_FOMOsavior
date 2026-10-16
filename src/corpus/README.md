# corpus

Follows the hot open-source projects in each area and keeps the texts about them — README, release notes,
Hacker News threads — as cleaned, versioned documents in DuckDB. This is the RAG layer's input; chunking
and embeddings happen downstream. Design notes and sources: [RESEARCH.md](RESEARCH.md).

## Use it

Once: `cp .env.example .env` and put `GITHUB_TOKEN` in it (or in `secrets/github_token`). Needs Docker.

| you want | command | result |
|---|---|---|
| 1. auto-update, hands off | `./scripts/corpus_up.sh` | daemon: select projects, fetch, clean, store, check — now and every 24 h, survives reboots. Also starts the dashboard. Logs: `data/logs/corpus.log` |
| 2. the data, for RAG | `./scripts/corpus_export.sh [since-date]` | `data/docs.jsonl`, one cleaned document per line (full, or only changes since a date). Python: `from corpus.api import docs, hot` |
| 3. the dashboard | `./scripts/corpus_dashboard.sh` | http://localhost:8501, one read-only page |

Stop: `./scripts/corpus_down.sh`. Windows: `.\scripts\corpus_up.ps1`. `data/corpus.duckdb` is the writer's; readers use `docs.jsonl`.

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
daemon. `export-areas` writes the tracked projects in `domains.yaml` shape for the collector.

## Test

```bash
cd src/corpus && uv run pytest -q tests              # offline, seconds: fake GitHub/HN drive every path incl. versioning and the daemon loop
docker compose -f src/corpus/docker-compose.yml run --rm corpus selftest              # live, ~5 GitHub points: one real project into a temp DB, verify, delete
docker compose -f src/corpus/docker-compose.yml run --rm corpus check                 # the same invariants the daemon checks after every cycle
```
