# Credentials and Vertex AI login

Moved from the root README; nothing here is a secret.

## Which service needs what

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

## Vertex AI authentication (ADC)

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

