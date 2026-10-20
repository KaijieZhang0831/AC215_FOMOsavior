# FOMOsavior

**Know what's actually trending before you jump in.**

Developers and researchers have difficulty getting a reliable, verifiable answer to open-ended questions about a fast-changing open-source ecosystem, such as which projects in a given area are growing fastest and which are still active. FOMOsavior is an agent, inside a rule-based harness, that answers such questions with verifiable results over regularly collected and cached GitHub and Hacker News data: it recognizes vague metrics such as "recent," "active," or "popular" and asks the user or states the definition it uses, backs every answer with the SQL it ran and the time window it covered, and says so when the data cannot support an answer instead of guessing.

Team: Zun Cao, Monica Liu, Zihan Su, Yixuan Xin, Kaijie Zhang · AC215 Fall 2026 · Milestone 2 branch: `milestone2`

---

## Project structure

The layout follows the course [project-setup-template](https://github.com/dlops-io/project-setup-template/tree/milestone2): one folder per service under `src/`, each with its own `Dockerfile`, `pyproject.toml` (uv, locked), `README.md` and `tests/`, and one root `docker-compose.yml` that runs the whole stack.

```
.
├── docker-compose.yml        # the stack: every service below, plus the corpus pipeline (included from src/corpus)
├── .env.example              # settings template; copy to .env (git-ignored)
├── scripts/run_all.sh        # ONE COMMAND: corpus pipeline -> collector -> rag index -> snapshot -> API + web app
├── scripts/snapshot.sh       # dated data snapshot with hashes (data versioning)
├── config/                   # areas.yaml (63 areas the corpus follows), domains.yaml (repos the collector tracks)
├── benchmark/                # question sets and run reports (benchmark/README.md)
├── data/                     # git-ignored: DuckDB files, docs ledger, vector store, snapshots (DVC pointers only)
├── slides/                   # milestone presentations
└── src/
    ├── corpus/               # data-collector + data-processor: hot projects per area, their texts, metrics, data version
    ├── collector/            # data-collector: repo metrics (stars, events, HN, PyPI) into DuckDB
    ├── rag/                  # data-processor (embeddings): chunk docs.jsonl, Chroma vector store, retrieval
    ├── agent/                # api-service: question -> retrieve -> plan -> guarded SQL -> answer; POST /ask
    └── frontend/             # frontend-app: React page for the agent API
```

| Template service | Ours | Owner | What it does | Input → output |
|---|---|---|---|---|
| data-collector | `src/corpus` (stages `select`, `ingest`) | Kaijie | every day: find the hot projects of 63 areas (stars gained in 30 days), fetch their README / release notes / HN threads | `config/areas.yaml` + GitHub, HN → `data/corpus.duckdb` |
| data-collector | `src/collector` | scaffold (Nick) | repo metrics for the curated repos: stars, events, HN stories, PyPI downloads | `config/domains.yaml` + GitHub, HN, PyPI → `data/fomo.duckdb` |
| data-processor | `src/corpus` (stages `process`, `publish`, `verify`) | Kaijie | re-clean, validate against a pydantic contract, 15 pipeline metrics + drift, stamp a data version, publish | `corpus.duckdb` → `data/docs.jsonl`, `data/hot.json`, `data/docs/<day>.jsonl.gz`, `docs.manifest.json` |
| data-processor | `src/rag` | Monica | chunk the published documents, embed them, store in Chroma, retrieve by question | `data/docs.jsonl` → `data/vector_db/`; query → top-k chunks |
| api-service | `src/agent` (`agent`, `agent-api`) | Nick (LLM access: Zun) | retrieve → plan (Gemini) → SQL guard, read-only execution, one retry → answer (Gemini) → memory | `POST /ask {question, session_id}` → `AgentResponse` |
| frontend-app | `src/frontend` | Ivy | one page: domains, question box, answer / clarify / refuse / error cards, evidence panel | user → `POST /ask`; `AgentResponse` → cards |
| – | `benchmark/` | Kaijie (sets), Nick (scorer), Zun (gold SQL) | two question sets and the scorer | questions → `benchmark/results/` |

No PostgreSQL or Chroma server containers (the template's defaults): the data layer is DuckDB files and Chroma's embedded persistent mode under `data/`, so the stack needs nothing but the five images above.

## Quick start: one command

Prerequisites: Docker with Compose v2, a GitHub token.

```bash
git clone -b milestone2 https://github.com/KaijieZhang0831/FOMOsavior.git && cd FOMOsavior
cp .env.example .env            # put GITHUB_TOKEN in it; Google credentials are optional (see Credentials)
SAMPLE=1 ./scripts/run_all.sh   # ~2 minutes: the whole pipeline on a 2-area sample, then the web app on http://localhost:3000
./scripts/run_all.sh            # the real thing: 63 areas (the first corpus pass takes 1-2 h)
```

`run_all.sh` (Windows: `.\scripts\run_all.ps1`) builds every image and runs, each step in its own container:

1. **corpus** `select` → `ingest` → `process` → `publish` → `verify` (preflight first, metrics at the end);
2. **collector** `run` (repo metrics into `data/fomo.duckdb`);
3. **rag** `index` (`docs.jsonl` → `data/vector_db`);
4. **snapshot** (`scripts/snapshot.sh`: dated copy of what the serving containers read, with hashes);
5. **agent-api** + **frontend** stay up (`docker compose up -d agent-api frontend`).

Without Google credentials the agent runs with its offline fake LLM so the stack still comes up end to end; with `GCP_PROJECT` + ADC (or `GEMINI_API_KEY`) it uses Gemini 3.8 Flash. The same chain is also expressed as compose dependencies: `docker compose --profile pipeline up` runs select → … → verify → rag-index. Individual pieces:

```bash
docker compose run --rm corpus status                     # corpus: select | ingest | process | publish | check | metrics | snapshot | export
docker compose run --rm collector run                     # refresh repo metrics
docker compose run --rm rag query "what changed in ollama recently" --top-k 3
docker compose run --rm agent ask "Which Rust database projects gained the most stars in the past 30 days?"
docker compose run --rm agent evaluate --agent workflow    # score the agent on the benchmark
docker compose up -d agent-api frontend                   # http://localhost:3000, API docs on http://localhost:8000/docs
./scripts/corpus_up.sh                                    # unattended: the corpus pipeline every 24 h + dashboard on :8501
docker compose down                                       # stop everything
```

To work on the agent, API or frontend without any keys or collected data, use the offline mode (synthetic database, fake LLM, sample retrieval) described in [`src/agent/README.md`](src/agent/README.md).

## Architecture

```mermaid
flowchart LR
    AY["config/areas.yaml<br/>63 areas"] --> CP
    subgraph CORPUS ["corpus container: 5 stages, daily"]
        CP["select: hot projects<br/>by stars gained in 30 d"] --> IN["ingest: README,<br/>release notes, HN"] --> PR["process: clean,<br/>contract, metrics, drift,<br/>data version"] --> PB[publish] --> VF[verify]
    end
    PB --> DOCS[("data/docs.jsonl<br/>data/hot.json<br/>daily ledger")]
    DY["config/domains.yaml"] --> CO
    subgraph COLL ["collector container"]
        CO["scheduler, then GitHub,<br/>HN and PyPI APIs"]
    end
    CO --> DB[("data/fomo.duckdb")]
    DOCS --> RI["rag index:<br/>chunk + embed"] --> VDB[("data/vector_db<br/>Chroma")]
    subgraph API ["agent-api container"]
        Q["question + session"] --> RT[retrieve] --> LLM["plan: Gemini<br/>answer / partial / clarify / refuse"] --> G["SQL guard<br/>read-only, 1 retry"] --> ANS["answer: Gemini"] --> A[AgentResponse]
        A -. "memory, 5 turns" .-> Q
    end
    DOCS --> RT
    VDB -. "FOMO_RETRIEVER=rag" .-> RT
    DB --> G
    UI["frontend container"] -- "POST /ask" --> Q
    B["benchmark/"] --> E["agent evaluate"] --> R["per-category scores"]
```

DuckDB allows one writer per file: the corpus and the collector each own a file, run and exit; `agent-api` opens `fomo.duckdb` read-only only while answering a request.

## Data versioning

Updates never overwrite history silently; every container's input can be traced to a dated version:

| Data | How it is versioned | Who reads it |
|---|---|---|
| corpus documents | **daily ledger** `data/docs/<day>.jsonl.gz`: versions first seen that day + tombstones, a day's file never changes; `data_version` = sha256 over all current (doc_id, content_hash), stamped in `docs.manifest.json`, `hot.json`, `dashboard.json` and `ingest_run`; with `CORPUS_DVC=1` the daemon pins every cycle (`dvc add` + `dvc push` + git tag `corpus_<version>`) | rag-index, agent (`FOMO_RETRIEVER=corpus`) |
| `data/fomo.duckdb`, `hot.json`, `docs.manifest.json`, `data/vector_db` | **dated snapshots** `data/snapshots/<UTC time>/` with `VERSION.json` (sha256 of each file, the corpus `data_version`, the git commit); taken at the end of every `run_all.sh`, or `./scripts/snapshot.sh` by hand; `--list` prints them | agent, agent-api (SQL); rag (query) |
| benchmark sets | git (`version`, `snapshot_date` in each file); the data they were answered on is a snapshot above | agent evaluate |

Snapshots live under `data/` (git-ignored). To keep them in a bucket: `dvc init && dvc remote add -d gcs gs://<bucket>/dvc`, then `dvc add data/snapshots/<time> && dvc push` and commit the `.dvc` pointer (`.gitignore` already keeps `data/*.dvc`). Details: [`src/corpus/README.md`](src/corpus/README.md) (ledger, DVC pin), [`benchmark/README.md`](benchmark/README.md).

## Evidence

| Component | Where |
|---|---|
| corpus: full run on the 2-area sample (log, input, outputs, metrics, checks) | [`src/corpus/examples/`](src/corpus/examples/README.md) |
| rag: one retrieval example | [`src/rag/retrieval_example.txt`](src/rag/retrieval_example.txt) |
| agent: sample `AgentResponse` per behavior; latency per step and comparison with plain / search-grounded Gemini | [`src/agent/examples/`](src/agent/examples/), [`src/agent/evidence/`](src/agent/evidence/README.md) |
| frontend: how each behavior is rendered | [`src/frontend/README.md`](src/frontend/README.md) |
| benchmark reports | `benchmark/results/` (git-ignored; produced by `agent evaluate` and `agent compare`) |
| stack running on the GCP VM | `slides/vm/` (instance list, `docker compose ps`) |
| app mock-up / wireframe (Milestone 1, refined) and the working skeleton | `slides/` (wireframe), `src/frontend/` (skeleton over `POST /ask`) |

## Deployment: GCP VM

The stack runs unchanged on one Compute Engine VM (Milestone 2: screenshot of the running instance and `docker compose ps` in `slides/vm/`).

```bash
# 1. VM: Compute Engine -> Create instance: e2-medium, Debian 12, 30 GB disk, region us-east1, allow HTTP
# 2. on the VM (SSH from the console):
curl -fsSL https://get.docker.com | sudo sh && sudo usermod -aG docker $USER && newgrp docker
git clone -b milestone2 https://github.com/KaijieZhang0831/FOMOsavior.git && cd FOMOsavior
cp .env.example .env && nano .env        # GITHUB_TOKEN; FOMO_LLM=fake until Vertex AI is enabled for the VM
SAMPLE=1 ./scripts/run_all.sh            # the whole pipeline on the sample, then API + web app
./scripts/corpus_up.sh                   # the 24 h corpus daemon + dashboard (loopback only)
docker compose ps                        # <- screenshot
# 3. reach the web app / API / dashboard from your laptop through an SSH tunnel (nothing is exposed publicly):
gcloud compute ssh <vm> -- -L 3000:localhost:3000 -L 8000:localhost:8000 -L 8501:localhost:8501
```

Credentials on the VM: the GitHub token is in the VM's `.env` only; for Gemini, enable the Vertex AI API, give the VM's service account `roles/aiplatform.user`, set `GCP_PROJECT` and `FOMO_LLM=vertex` in `.env` (no key file: the Google client libraries use the VM identity). To pull prebuilt images instead of building on the VM, push them to Artifact Registry and set `CORPUS_IMAGE` (corpus) in `.env`.

## Credentials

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
| `corpus` (all stages) | `GITHUB_TOKEN` (or a file at `secrets/github_token`), `CORPUS_DVC`, `CORPUS_IMAGE` | only for `dvc push` to GCS (on a VM: the VM's service account) |
| `collector` | `GITHUB_TOKEN`, `MAX_API_CALLS_PER_RUN` | – |
| `rag` | – | – (the embedding model runs locally) |
| `agent`, `agent-api` | `GCP_PROJECT`, `GCP_LOCATION`, `LLM_MODEL`; `FOMO_LLM`, `GEMINI_API_KEY`, `FOMO_RETRIEVER`, `FOMO_RETRIEVER_URL` (see [`src/agent/README.md`](src/agent/README.md)) | your ADC file via `docker-compose.override.yml` (or a key at `secrets/llm-service-account.json`); none with `FOMO_LLM=gemini` or `fake` |
| `frontend` | `VITE_API_URL` (build time), `FRONTEND_PORT` | – |

| Command | Needs |
|---|---|
| `docker compose config`, `docker compose build` | no credentials |
| `collector status`, `corpus status`, `--help` on any service | nothing: local files only |
| `agent evaluate --agent gold`, `agent evaluate --fill-expected` | no credentials (no LLM call), but collected data in `data/fomo.duckdb` |
| `corpus select / ingest`, `collector run` | GitHub: `GITHUB_TOKEN` (HN and PyPI need no key). Without it the collector runs unauthenticated at 60 requests/hour; the corpus preflight refuses to start |
| `agent ask`, `agent evaluate`, `agent-api` | GCP: `GCP_PROJECT` and Google credentials (ADC, below); Vertex AI calls are billed. `FOMO_LLM=gemini` needs only `GEMINI_API_KEY`; `FOMO_LLM=fake` needs nothing (offline mode) |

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

   On macOS / Linux, swap the two `source:` lines as the file explains. The override mounts only the ADC file, read-only, into `agent` and `agent-api`; no other service gets it. Until you have logged in, agent commands fail with a bind-mount error instead of creating an empty folder.
4. Check the setup without printing any secret:

   ```bash
   docker compose config --quiet    # no output means the configuration is valid
   docker compose run --rm --entrypoint python agent -c "import os, google.auth; c, _ = google.auth.default(); print(os.environ['GOOGLE_APPLICATION_CREDENTIALS'], type(c).__name__)"
   ```

   The second command prints the credential path and `Credentials` without contacting Google. Don't share the output of a plain `docker compose config`: it contains your `.env` values.

On the GCP VM no file is needed at all: enable the Vertex AI API, give the VM's service account `roles/aiplatform.user`, and the Google client libraries pick up the VM identity automatically.

To use another setup (for example a service-account key in `secrets/`), rename or delete your `docker-compose.override.yml`, or run Compose with only the base file: `docker compose -f docker-compose.yml ...` (an explicit `-f` skips the override).

Never commit the ADC file or a service-account key. The ADC file holds a long-lived refresh token that acts as you, with all your permissions; a key acts as its service account. Anyone holding either can use the project and its billing, and git history keeps them even after deletion. `.gitignore` covers `.env`, `secrets/` and `docker-compose.override.yml`, but `git add -f` would bypass it.

**Windows note.** On one Windows setup (Docker Desktop, Compose v5.6, buildx v0.37), `docker compose build` failed with `additional privileges requested: pass "--allow=fs.read=src\agent\Dockerfile"` when the terminal's working directory used a lowercase drive letter (`c:\...`); the same command from the usual `C:\...` path worked. If you see it, `cd` to the uppercase path and retry.

## Data model

`src/collector/collector/schema.sql` defines raw tables (written by the collector) and a **semantic layer of views**, the only thing the LLM sees and the gold-SQL benchmark is written against:

| View | Meaning |
|---|---|
| `repos` | latest state per repo: stars_total, archived, domain, created_at |
| `repo_daily_metrics` | per repo per day: stars_new, forks_new, pushes, prs_merged, releases |
| `hn_stories` | HN stories linking to a repo (score at fetch time) |
| `packages`, `pypi_daily_downloads` | PyPI package ↔ repo, daily downloads without mirrors |
| `data_breaks` | known measurement changes the agent must respect (PyPI 2026-08-24, GH Archive 2025-05-23) |

The corpus's documents (`data/docs.jsonl`: doc_id, doc_type, repo_name, domain, title, text, valid_from / valid_to, content_hash, meta) and hot lists (`data/hot.json`) are described in [`src/corpus/README.md`](src/corpus/README.md).

## Benchmark

Two question sets, scored by `agent evaluate` ([`benchmark/README.md`](benchmark/README.md)): `questions_ms2.json` (26 gold-SQL questions, scored by result rows) and `questions_ms2_kaijie.json` (43 reference-answer questions with must-address / red-flag rubrics, scored by behavior and an LLM judge). `agent compare` puts the agent next to plain and search-grounded Gemini and logs the latency of every step.

```bash
docker compose run --rm agent evaluate --fill-expected      # on a frozen snapshot; then two members verify and sign verified_by
docker compose run --rm agent evaluate --agent gold         # sanity check, should be 100 %
docker compose run --rm agent evaluate --agent workflow
```

## Development and tests

Each service is a uv project with its own lockfile and tests; CI (`.github/workflows/test.yml`) runs all four Python test suites on every pull request and validates the compose stack.

```bash
cd src/collector && uv run pytest -q tests   # 7:  fake GitHub API, temp DuckDB
cd src/corpus    && uv run --group dev pytest -q tests   # 29: cleaning idempotence (hypothesis), contract, metrics, drift, ledger, DVC pin
cd src/rag       && uv run pytest -q tests   # 3:  chunking
cd src/agent     && uv run pytest -q tests   # 56: scripted LLMs, adapters for rag / corpus formats, API, every gold SQL on a synthetic snapshot
```

Live checks that use the network: `docker compose run --rm corpus selftest` (one real project into a temp database), `docker compose run --rm corpus check` (the invariants the daemon checks after every cycle).

## Milestone 2 checklist

- [x] Every component in its own container with `Dockerfile`, uv `pyproject.toml` + `uv.lock`, `README.md`, `tests/` (frontend: `package.json`)
- [x] One root `docker-compose.yml`; the whole pipeline from one command (`scripts/run_all.sh`)
- [x] Data versioning: corpus daily ledger + `data_version`, dated snapshots with hashes, DVC hooks
- [x] Evidence per container: logs, sample input, output artifacts (see Evidence)
- [x] RAG retrieval example; agent latency per step and comparison with plain Gemini (`src/agent/evidence/`)
- [x] App skeleton: React frontend over `POST /ask`
- [ ] Stack running on the GCP VM: screenshot in `slides/`
- [ ] Gold answers verified by hand (`expected_result`, `verified_by` in `benchmark/questions_ms2.json`)
- [ ] Slides (motivation, what we built, evaluation, conclusions, next steps) in `slides/`

## Status and next steps

- [x] Corpus: 63 areas, hot-project selection, README / release notes / HN ingestion, contract, metrics + drift, daily ledger, dashboard, 24 h daemon
- [x] Collector: GitHub snapshots + incremental events, HN, PyPI; rule-based scheduler; ingestion log
- [x] RAG: heading-aware chunking, Chroma store, retrieval
- [x] Agent workflow + `POST /ask` API; offline mode; latency per step; comparison with plain LLMs
- [x] Frontend over the API
- [ ] Feed the corpus's 63-area project lists to the collector (`corpus export-areas` → `domains.yaml`), so SQL questions cover every area
- [ ] RAG as a service (`POST /retrieve`) with `repo_name` / `source_url` in results; chunk-size comparison; hybrid retrieval / reranking
- [ ] Freeze a snapshot with DVC on GCS; fill and verify expected results
- [ ] MS3: learned refresh scheduler on `ingestion_log` (or LoRA NL→SQL); Cloud Run jobs for the daily pipelines

Known limitations: the GitHub events API returns only the latest 300 events per repo, so very active repos can lose events between polls (`gap_detected` in `ingestion_log`; the scheduler then polls them more often). HN matching only catches stories that link directly to the GitHub repo. The frontend's domain list is static.
