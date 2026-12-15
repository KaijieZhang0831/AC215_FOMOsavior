<p align="center">
  <picture>
    <source media="(prefers-color-scheme: light)" srcset="src/frontend/public/logo/fomosavior_logo_pill_eyes_dark_bg.svg">
    <img src="src/frontend/public/logo/fomosavior_logo_pill_eyes.svg" alt="FOMOsavior logo" width="360">
  </picture>
</p>

# FOMOsavior

**Know what's actually trending before you jump in.**

Ask what is hot in an area of open source, or whether a project is still alive, and FOMOsavior answers from GitHub
and Hacker News data it collects every day. Every answer shows its work: the SQL that ran, what the metric means,
the time window and the documents it cited. A vague question gets one question back, and a question the data
cannot answer gets a plain no.

Zun Cao, Monica Liu, Zihan Su, Yixuan Xin, Kaijie Zhang. AC215, Harvard, Fall 2026.

**Live app:** http://35.237.93.38 (Google Kubernetes Engine, answering with Gemini 3.8 Flash; plain HTTP, no domain).
QR code: [`fomosavior_qr.png`](slides_n_screenshots/fomosavior_qr.png).
**Video:** [link to be added](#) · **Blog post:** [AC215 projects site](https://harvard-iacs.github.io/AC215-Projects/projects/ac215-fall-2026/fomosavior/)

<table>
<tr>
<td width="62%"><img src="docs/ms5_evidence/ui/live_home_desktop_dark.png" alt="The home page of the live app: a question field, example questions and the tracked areas"></td>
<td width="38%"><img src="docs/ms5_evidence/ui/answer_mobile_dark.png" alt="An answer on a phone: the result table and the evidence behind it"></td>
</tr>
<tr>
<td align="center">The live app on GKE</td>
<td align="center">An answer on a phone (local preview, offline model)</td>
</tr>
</table>

## Milestone 5

| Requirement | Where it is | State |
|---|---|---|
| The app on a Kubernetes cluster | [`k8s/`](k8s/README.md), [`infra/`](infra/README.md) (Pulumi), [`scripts/deploy_gke.sh`](scripts/deploy_gke.sh) | Live on GKE since 12/12; real model since 12/13 |
| Scaling up and down, with commands and logs | [Scaling](docs/deployment.md#9-scaling), [GKE log](docs/ms5_evidence/gke_scale_demo.txt) | 2 → 4 → 2 frontend pods, 753 of 753 requests answered |
| Unit tests in every container, on every pull request | [`test.yml`](.github/workflows/test.yml), [`docs/testing.md`](docs/testing.md) | 11 CI jobs, all passing on the final `main` |
| Integration tests of the API on every pull request | the `e2e`, `e2e-retrieval` and `kubernetes` jobs in [`test.yml`](.github/workflows/test.yml) | Passing: Docker Compose and a kind cluster, with a browser |
| Deploy to the cluster on a merge to `main` | [`deploy.yml`](.github/workflows/deploy.yml) | Ran on every passing push from 12/12 to 12/14; frozen for the showcase since ([why](docs/deployment.md#8-ci-and-continuous-deployment)) |
| At least 70% line coverage, and what is untested | [`docs/testing.md`](docs/testing.md) | Every Python service at 95% or more; the gate fails a suite under 70% |
| Preprocessing, training and evaluation in one pipeline | [`src/training/`](src/training/), [ML workflow](#the-ml-workflow-and-the-model-gate) | Vertex AI pipeline, runs of 11/11 and 11/12 |
| Retraining started by new data or code | [`training.retrain check`](benchmark/evaluation/promotion_gate.md#automated-retraining-and-the-deployment-decision-milestone-5) | Detects new data or a changed prompt; a person starts the run ([Known issues](#known-issues-and-limitations)) |
| Only models past a threshold are deployed | [The model gate](#the-ml-workflow-and-the-model-gate) | The gate decides; the tuned model did not pass, so the base model serves |

The evidence for each line, item by item, and the history of every milestone: [`docs/project-history.md`](docs/project-history.md).

## How it works

```mermaid
flowchart LR
    src[(GitHub +<br/>Hacker News)] --> corpus[corpus<br/>collect, clean, version]
    corpus --> db[(DuckDB<br/>metrics)]
    corpus --> idx[(vector index<br/>139,307 chunks)]
    you((you)) --> fe[frontend<br/>React]
    fe --> agent[agent-api<br/>FastAPI]
    agent --> rag[rag-api<br/>hybrid search]
    rag --> idx
    agent --> db
    agent -.-> gemini[Gemini 3.8 Flash<br/>Vertex AI]
```

- **Data.** Once a day the corpus tracks 63 areas on GitHub and Hacker News and keeps the 20 fastest-growing
  projects in each. It writes two things: a DuckDB database of metrics (stars, releases, pushes) and the documents
  (READMEs, release notes, discussions). Each release is versioned in Cloud Storage.
  [`src/corpus/`](src/corpus/)
- **Retrieval.** The documents are cut into 139,307 chunks and embedded with MiniLM. Keyword and vector search
  are merged by rank. [`src/rag/`](src/rag/)
- **The agent.** For each question it retrieves up to five passages, has Gemini decide whether to answer, ask
  back or refuse and write one SQL query, runs that query read-only, and has Gemini write the answer from what
  came back. Common area rankings take a fast path with a fixed query and one model call.
  [`src/agent/`](src/agent/)
- **The page.** A React app that shows the answer next to its SQL, definition, time window and sources.
  [`src/frontend/`](src/frontend/)

The full design, with data flow, sequence diagrams and the API contract: [`docs/design.md`](docs/design.md).

## Prerequisites and setup

You need Docker (with Compose v2) and git. Nothing else, and no credentials, for the demo:

```bash
git clone https://github.com/KaijieZhang0831/AC215_FOMOsavior.git
cd AC215_FOMOsavior
./scripts/run_all.sh --demo          # Windows: .\scripts\run_all.ps1 -Demo
```

Then open http://localhost:3000 (the API's interactive docs are at http://localhost:8000/docs). The demo runs the
real code with an offline stand-in for Gemini and a synthetic database, so it shows how the parts work together,
not how good the answers are. Stop it with `./scripts/run_all.sh --demo-down`.

To run the whole pipeline on real data, copy `.env.example` to `.env`, add a GitHub token, and sign in to Google
Cloud with `gcloud auth application-default login`; then run `./scripts/run_all.sh`. The variables are explained
in [`.env.example`](.env.example) and [`docs/project-history.md`](docs/project-history.md#credentials).

## Deployment instructions

The app runs on GKE Autopilot. One script does everything, and two of its steps are read-only rehearsals:

```bash
export PULUMI_BACKEND_URL=gs://ac215-508704-pulumi-state PULUMI_CONFIG_PASSPHRASE=
scripts/deploy_gke.sh check      # read-only: tools, login, project, data and quotas
scripts/deploy_gke.sh plan       # read-only: what Pulumi and Kubernetes would create
scripts/deploy_gke.sh deploy     # creates the cluster and deploys; asks first, about 12 minutes
scripts/deploy_gke.sh destroy    # removes what deploy created, and nothing else
```

You need `gcloud` (signed in, with the GKE auth plugin), `kubectl`, `pulumi` and `uv`. A new cluster answers with
the offline model; the real one is switched on by hand:

```bash
scripts/deploy_gke.sh llm vertex   # the real model; asks for confirmation
scripts/deploy_gke.sh llm fake     # stops every model call at once
```

After a merge to `main`, GitHub Actions runs the tests and, while the repository variable `GKE_DEPLOY_ENABLED`
is `true`, builds the three images and rolls them out. The same app also runs on a local cluster with
`scripts/k8s_local.sh up`. Everything about the deployment, from identities to cost: [`docs/deployment.md`](docs/deployment.md).

## Usage details and examples

Type a question on the page, or pick an example. Three that show the main behaviors:

| Question | What you get |
|---|---|
| Which AI agents projects gained the most stars in the past 30 days? | An answer with a ranked table, the SQL and the time window |
| What is uv? | An answer from the project's README, with the source linked |
| Which companies use uv in production? | A refusal that says why: the data does not cover company adoption |

The API behind the page:

```bash
curl -X POST http://35.237.93.38/api/ask -H 'Content-Type: application/json' \
     -d '{"question": "Which AI agents projects gained the most stars in the past 30 days?"}'
```

The response carries `behavior` (answer, partial, clarify, refuse or error), `answer`, `sql`, `table`,
`definition`, `data_window` and `sources`. Reply to a clarifying question with the same `session_id` to continue
the conversation. `GET /api/health` reports the model in use and whether model calls have been stopped.

## The ML workflow and the model gate

The training workflow fine-tunes the step that writes answers, and runs as a Vertex AI pipeline in three steps:
build the tuning data from the benchmark with the same prompt the live agent sends, tune Gemini 3.5 Flash with
LoRA, and evaluate the tuned, base and deployed models on the same 85 held-out questions. Every run is tracked
in Weights & Biases (project `fomosavior`).

A new model replaces the deployed one only if it passes five criteria fixed before the results were seen: better
rubric coverage with a 95% interval above zero, no drop in behavior accuracy beyond five points, no more red flags,
fewer than 5% invalid items, and all of that in two runs. The tuned model scored 0.028 lower than the deployed
one (95% interval −0.060 to +0.003), so the gate kept the deployed model. `python -m training.retrain check`
detects new data or a changed prompt and says when a retraining run is due.
Details: [`promotion_gate.md`](benchmark/evaluation/promotion_gate.md), [`src/training/`](src/training/).

## Testing

| Suite | Tests | Line coverage |
|---|---:|---:|
| `src/agent` (API and backend) | 373 | 96.2% |
| `src/rag` (retrieval service) | 85 | 96.7% |
| `src/corpus` (data pipeline) | 57 | 95.2% |
| `src/training` (tuning, evaluation, gate) | 186 | 95.1% |
| `infra` (Pulumi, manifests, deploy script, workflows) | 201 | 100% of the Pulumi program |
| `src/frontend` (Vitest) | 82 | not measured |

Plus 45 browser tests (Playwright) and end-to-end checks on Docker Compose and a kind cluster. None of them needs
credentials or a real model. How to run each suite, and what is not tested: [`docs/testing.md`](docs/testing.md).

## Known issues and limitations

- **Plain HTTP and no domain.** The address belongs to the load balancer and would change if the frontend Service
  were created again.
- **The documents are older than the metrics.** Repository metrics run through 2026-12-13; READMEs and release
  notes come from the reviewed snapshot of 2026-10-28.
- **Answers take 15 to 35 seconds**, almost all of it in two Gemini calls; area rankings on the fast path take
  about 9 seconds.
- **The agent can be too willing to answer.** Some questions it should refuse get a partial answer instead.
- **Retraining and promotion are not automatic.** The check and the gate tell a person what to do; no workflow
  starts training or changes the model.
- **Continuous deployment is frozen** after the showcase, and while it is on, no reviewer stands between a push to
  `main` and the public app.
- **State lives in one pod.** Conversations and request limits reset when `agent-api` restarts; the stop after a
  refused model call does too.
- **The trends page uses simulated questions**, and says so.

The full list, with owners: [`k8s/README.md`](k8s/README.md#known-limitations) and
[`docs/deployment.md`](docs/deployment.md#14-open-safety-items).

## Repository layout

```
src/corpus/     daily collection, cleaning and versioning of GitHub and Hacker News data
src/rag/        chunking, embedding and the retrieval service
src/agent/      the agent and its FastAPI service
src/training/   fine-tuning, evaluation, the promotion gate and the Vertex AI pipeline
src/frontend/   the React page
k8s/            Kubernetes manifests (local and GKE)
infra/          the GKE cluster and its identities in Pulumi
scripts/        one-command start, deployment and helpers
benchmark/      questions, gold queries and evaluation reports
docs/           design, deployment, testing, evidence and the project history
```

Each service has its own README. Earlier milestones are on the branches `milestone2`, `milestone3` and
`milestone4`.
