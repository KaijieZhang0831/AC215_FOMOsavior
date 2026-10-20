# FOMOsavior (WIP)

**Know what's actually trending before you jump in.**

Developers and researchers have difficulty getting a reliable, verifiable answer to open-ended questions about a fast-changing open-source ecosystem, such as which projects in a given area are growing fastest and which are still active. We are building an agent, inside a rule-based harness, that answers such questions with verifiable results over regularly collected and cached GitHub and Hacker News data: it recognizes vague metrics such as "recent," "active," or "popular" and asks the user or states the definition it uses, backs every answer with the SQL it ran and the time window it covered, and says so when the data cannot support an answer instead of guessing.

Team: Zun Cao, Monica Liu, Zihan Su, Yixuan Xin, Kaijie Zhang · AC215 Fall 2026

---

## Quick start (from a fresh clone)

Prerequisites: Docker with Compose v2.

```bash
git clone https://github.com/KaijieZhang0831/FOMOsavior.git
cd FOMOsavior

# 1. credentials (both are git-ignored; see "Credentials" below)
cp .env.example .env                  # Windows PowerShell: Copy-Item .env.example .env
#    add GITHUB_TOKEN (collector) and GCP_PROJECT (agent) to .env;
#    for the agent's Vertex AI access, set up ADC (see "Vertex AI authentication (ADC)" below)

# 2. build the containers
docker compose build

# 3. collect data (first run fetches every repo in config/domains.yaml)
docker compose run --rm collector run
docker compose run --rm collector status

# 4. ask a question / run the benchmark / start the API for the frontend
docker compose run --rm agent ask "Which Rust database projects gained the most stars in the past 30 days?"
docker compose run --rm agent evaluate
docker compose up agent-api           # http://localhost:8000/docs
```

To work on the agent, API or frontend without any keys or collected data, use the offline mode (synthetic database, fake LLM, sample retrieval) described in [`src/agent/README.md`](src/agent/README.md).

### Credentials

`.env` and `secrets/` are git-ignored: never commit real values. Create `.env` from the template, then fill it in:

```powershell
Copy-Item .env.example .env           # Windows PowerShell
```

```bash
cp .env.example .env                  # macOS / Linux
```

Compose reads `.env` automatically and passes each service only the variables it uses; a variable set in your shell overrides `.env`. `.env` is optional: without it Compose still validates and builds, and a missing credential is passed as empty, never as a placeholder.

| Service | Variables from `.env` | Google credentials |
|---|---|---|
| `collector` | `GITHUB_TOKEN`, `MAX_API_CALLS_PER_RUN` | – |
| `agent`, `agent-api` | `GCP_PROJECT`, `GCP_LOCATION`, `LLM_MODEL`; `FOMO_LLM`, `GEMINI_API_KEY`, `FOMO_RETRIEVER`, `FOMO_RETRIEVER_URL` (see [`src/agent/README.md`](src/agent/README.md)) | your ADC file via `docker-compose.override.yml` (or a key at `secrets/llm-service-account.json`); none with `FOMO_LLM=gemini` or `fake` |

| Command | Needs |
|---|---|
| `docker compose config`, `docker compose build` | no credentials |
| `collector init`, `collector status`, `--help` on either service | nothing: local DuckDB only, no network calls |
| `agent evaluate --agent gold`, `agent evaluate --fill-expected` | no credentials (no LLM call), but collected data in `data/fomo.duckdb`; run `--fill-expected` only on the frozen snapshot (see Benchmark) |
| `collector run` | GitHub: `GITHUB_TOKEN` (HN and PyPI need no key). Without it the run is unauthenticated, 60 requests/hour (the last line prints `rate limit left`), and repos over the limit fail with an error per repo |
| `agent ask`, `agent evaluate`, `agent-api` | GCP: `GCP_PROJECT` and Google credentials (ADC, see below); Vertex AI calls are billed. Without them every answer is an error, with no fallback answer. `FOMO_LLM=gemini` needs only `GEMINI_API_KEY`; `FOMO_LLM=fake` needs nothing (offline mode) |

### Vertex AI authentication (ADC)

The agent signs in to Vertex AI as you, through Application Default Credentials (ADC), so nobody needs a service-account key. One-time setup per person:

1. Install the [Google Cloud CLI](https://cloud.google.com/sdk/docs/install).
2. Log in and choose the project (the team project or your own; your account needs the Vertex AI User role, `roles/aiplatform.user`, on it), then put the same ID in `.env` as `GCP_PROJECT`:

   ```bash
   gcloud auth application-default login
   gcloud config set project <project-id>
   gcloud auth application-default set-quota-project <project-id>
   ```

3. Create your personal Compose override from the template. Compose loads `docker-compose.override.yml` automatically, and it is git-ignored, so your local paths stay on your machine:

   ```powershell
   Copy-Item docker-compose.adc.example.yml docker-compose.override.yml   # Windows PowerShell
   ```

   ```bash
   cp docker-compose.adc.example.yml docker-compose.override.yml          # macOS / Linux
   ```

   On macOS / Linux, swap the two `source:` lines as the file explains. The override mounts only the ADC file, read-only, into `agent` and `agent-api`; the collector never gets it. Until you have logged in, agent commands fail with a bind-mount error instead of creating an empty folder.
4. Check the setup without printing any secret:

   ```bash
   docker compose config --quiet    # no output means the configuration is valid
   docker compose run --rm --entrypoint python agent -c "import os, google.auth; c, _ = google.auth.default(); print(os.environ['GOOGLE_APPLICATION_CREDENTIALS'], type(c).__name__)"
   ```

   The second command prints the credential path and `Credentials` without contacting Google. Don't share the output of a plain `docker compose config`: it contains your `.env` values.

To use another setup (for example a service-account key in `secrets/`), rename or delete your `docker-compose.override.yml`, or run Compose with only the base file: `docker compose -f docker-compose.yml ...` (an explicit `-f` skips the override).

Never commit the ADC file or a service-account key. The ADC file holds a long-lived refresh token that acts as you, with all your permissions; a key acts as its service account. Anyone holding either can use the project and its billing, and git history keeps them even after deletion. `.gitignore` covers `.env`, `secrets/` and `docker-compose.override.yml`, but `git add -f` would bypass it.

**Windows note.** On one Windows setup (Docker Desktop, Compose v5.6, buildx v0.37), `docker compose build` failed with `additional privileges requested: pass "--allow=fs.read=src\agent\Dockerfile"` when the terminal's working directory used a lowercase drive letter (`c:\...`); the same command from the usual `C:\...` path worked. This was specific to that environment, not a general Docker limitation. If you see it, `cd` to the uppercase path and retry.

## Architecture

```mermaid
flowchart LR
    subgraph collector container
        S[scheduler<br/>rule-based v1] --> GH[GitHub API<br/>repo state + events]
        GH --> HN[HN Algolia API]
        PY[pypistats.org]
    end
    GH & HN & PY --> DB[(DuckDB<br/>data/fomo.duckdb<br/>versioned with DVC)]
    GH --> LOG[(ingestion_log)]
    LOG -. MS3 training data .-> S
    subgraph agent container
        Q[question + session] --> RT[retrieve<br/>RAG context] --> LLM[plan: Gemini<br/>answer / clarify / refuse] --> G[SQL guard<br/>read-only, 1 retry] --> ANS[answer: Gemini] --> A[answer + SQL + table + sources]
        A -. short-term memory .-> Q
    end
    DB --> G
    UI[frontend] -- POST /ask --> Q
    B[benchmark/questions_ms2.json] --> E[evaluate] --> R[per-category accuracy]
    A --> E
```

| Container | What it does | Input → output |
|---|---|---|
| `collector` | Batch job. The scheduler picks which repos are due (under an API-call budget), fetches repo state and new events from GitHub, matching HN stories, and PyPI downloads. Logs every fetch to `ingestion_log`. | `config/domains.yaml` + APIs → `data/fomo.duckdb` |
| `agent` | NL→SQL agent workflow (retrieval, plan, guarded SQL with one retry, answer step, short-term memory), the one-call baseline it is compared against, and the benchmark runner. Opens the DB **read-only** with external file access disabled. | question + DB → behavior (answer/clarify/refuse/error), answer text, SQL, table, sources |
| `agent-api` | Same image as `agent`, serving `POST /ask` for the frontend. Contract and examples: [`src/agent/README.md`](src/agent/README.md). | HTTP JSON in → `AgentResponse` JSON out |

The collector and `agent` are run-to-completion jobs: DuckDB allows one writer at a time, so the collector runs, writes and exits; the agent only reads. `agent-api` holds a read-only connection only while answering a request. In deployment the collector becomes a scheduled Cloud Run Job.

## Data model

`src/collector/collector/schema.sql` defines raw tables (written by the collector) and a **semantic layer of views** — the only thing the LLM sees and the benchmark is written against:

| View | Meaning |
|---|---|
| `repos` | latest state per repo: stars_total, archived, domain, created_at |
| `repo_daily_metrics` | per repo per day: stars_new, forks_new, pushes, prs_merged, releases |
| `hn_stories` | HN stories linking to a repo (score at fetch time) |
| `packages`, `pypi_daily_downloads` | PyPI package ↔ repo, daily downloads without mirrors |
| `data_breaks` | known measurement changes the agent must respect (PyPI 2026-08-24, GH Archive 2025-05-23) |

Repos are keyed by GitHub `repo_id`, so renames and transfers don't split history. Stars per day are derived from consecutive snapshots, so history starts when we start collecting (backfill: see TODO).

## Benchmark

`benchmark/questions_ms2.json` — 26 questions in 8 categories: ranking/growth, activity, time-window comparison, cross-source, domain overview, ambiguous (→ clarify), unanswerable (→ refuse), data-break. Each item stores the question, category, expected behavior, metric definition, gold SQL, expected result, snapshot date and `verified_by`.

Workflow:

```bash
# 1. freeze the snapshot: dvc add data/fomo.duckdb && git commit && dvc push
# 2. run the gold SQL on it to fill expected_result
docker compose run --rm agent evaluate --fill-expected
# 3. two team members check every expected_result by hand and add their names to verified_by
# 4. score the agent (results go to benchmark/results/)
docker compose run --rm agent evaluate
```

Scoring is by execution result, not SQL text, reported per category. `--agent gold` runs the gold SQL as the agent — a sanity check that should score 100%.

## Data versioning (DVC)

```bash
dvc init
dvc remote add -d gcs gs://<bucket>/dvc
dvc add data/fomo.duckdb      # creates data/fomo.duckdb.dvc -> commit that file
git add data/fomo.duckdb.dvc .dvc/config && git commit -m "snapshot 2026-10-15"
dvc push
```

## Development

Each service is a uv project with its own lockfile and tests:

```bash
cd src/collector && uv run pytest -q tests   # fake GitHub API, temp DuckDB
cd src/agent && uv run pytest -q tests       # scripted LLMs, API, synthetic snapshot; all 19 gold SQL queries run
```

Tests run in CI on every push (`.github/workflows/test.yml`).

## Status and TODO

- [x] Repo skeleton, docker-compose, secrets handling
- [x] Collector: GitHub snapshots + incremental events, HN, PyPI; rule-based scheduler; ingestion log
- [x] Schema + semantic-layer views; data-break registry
- [x] Baseline agent + SQL guard; benchmark runner with per-category scores
- [x] Agent workflow (retrieval hook, plan, SQL retry, answer step, short-term memory) + `POST /ask` API; offline mode with fake LLM / retrieval / data
- [ ] Run the workflow with real Gemini credentials; plug in the real RAG retriever
- [ ] Freeze first snapshot with DVC; fill + verify expected results (2 people per item)
- [ ] Run the baseline on the benchmark and record numbers
- [ ] Star-history backfill (GitHub star-history endpoint / GH Archive before 2025-05)
- [ ] deps.dev collector
- [ ] Review the Rust database seed list in `config/domains.yaml`
- [ ] MS3: harness (clarification step, result validator, data-break check, refusal path)
- [ ] MS3: trained model — refresh-scheduler classifier on `ingestion_log` (or LoRA NL→SQL)
- [ ] Deploy collector as a scheduled Cloud Run Job

Known limitations: the GitHub events API returns only the latest 300 events per repo, so very active repos can lose events between polls (`gap_detected` in `ingestion_log` records when this happens; the scheduler then polls that repo more often). HN matching only catches stories that link directly to the GitHub repo.
