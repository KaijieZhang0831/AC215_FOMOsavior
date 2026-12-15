<p align="center">
  <picture>
    <source media="(prefers-color-scheme: light)" srcset="src/frontend/public/logo/fomosavior_logo_pill_eyes_dark_bg.svg">
    <img src="src/frontend/public/logo/fomosavior_logo_pill_eyes.svg" alt="FOMOsavior" width="360">
  </picture>
</p>

<h3 align="center">Escape the hype. Find the signal.</h3>

<p align="center">Explore open-source projects through GitHub metrics and project documentation.<br>
  <sub>Harvard APCOMP 215 — Advanced Practical Data Science (MLOps & LLMOps), Fall 2026<br>
  Zun Cao · Monica Liu · Zihan Su · Yixuan Xin · Kaijie Zhang</sub>
</p>

<p align="center">
  <a href="http://35.237.93.38"><b>Live demo</b></a> · <a href="https://youtu.be/DMSzrWrb3ao"><b>Watch demo</b></a> · <a href="https://harvard-iacs.github.io/AC215-Projects/projects/ac215-fall-2026/fomosavior/"><b>Project blog</b></a> · <a href="#documentation--project-information"><b>Documentation</b></a><br>
  <sub>The live demo is a temporary course deployment; its availability may change.</sub>
</p>

<p align="center">
  <a href="config/areas.yaml"><b>63</b></a> technical areas · <a href="src/frontend/src/domains.json"><b>2,433</b></a> repositories · <a href="docs/ms5_evidence/gke_deploy.txt"><b>139,307</b></a> indexed passages<br>
  <sub>Repository metrics through 2026-12-13 · documents as of 2026-10-28 · neither updates live</sub>
</p>

## Every answer shows its work

<a href="docs/ms5_evidence/README.md#the-answer-in-the-readme">
  <picture>
    <source media="(prefers-color-scheme: light)" srcset="docs/ms5_evidence/ui/replay_answer_desktop_light.png">
    <img src="docs/ms5_evidence/ui/replay_answer_desktop_dark.png" alt="The answer to 'Which Python projects have gained the most stars in the past 30 days?': on the left a ranked list of ten repositories and the result table; on the right the evidence panel with the metric definition, the data window 2026-03-31 to 2026-12-13 and the SQL query">
  </picture>
</a>

<sub>Saved production response replay: the deployed app's Gemini answer of 2026-12-14, shown again in the live page ([answer, SQL and saved response](docs/ms5_evidence/README.md#the-answer-in-the-readme)).</sub>

Beside the answer, when they apply: the SQL behind the numbers, the metric's definition, the dates the data covers and the passages cited. This question took the deterministic fast path: a fixed, tested query, with the model writing only the text. On the general planner path the model also plans the answer and writes the SQL, which a read-only guard checks before it runs. Vague questions can get a question back; questions outside the data, a refusal that says why.

## Quick start

**Online:** open the [live demo](http://35.237.93.38) and pick *Rising Python repos*.

**On your machine:** you need git, Docker with Compose v2, and Bash (Linux, macOS, Git Bash) or PowerShell. No API key or cloud login; the first start builds two images.

```bash
git clone https://github.com/KaijieZhang0831/AC215_FOMOsavior.git
cd AC215_FOMOsavior
./scripts/run_all.sh --demo        # Windows PowerShell: .\scripts\run_all.ps1 -Demo
```

Then open http://localhost:3000 (API docs: http://localhost:8000/docs). The demo runs the real code on a small synthetic database with an offline stand-in for Gemini, so its answers start with `[fake LLM]`: it shows how the parts fit together, not answer quality. The full pipeline on real data needs a GitHub token ([design.md, section 9](docs/design.md#9-local-startup-and-deployment-readiness)).

To stop the demo:

```bash
./scripts/run_all.sh --demo-down   # Windows PowerShell: .\scripts\run_all.ps1 -DemoDown
```

## What you can ask

| Question | What comes back |
|---|---|
| Which Python projects have gained the most stars in the past 30 days? | a ranking from a fixed SQL query, with the metric, the data window and a burst flag |
| What is uv? | an answer from uv's README, with the passage cited |
| How many repositories are tracked in the AI agents and agent frameworks area? | one exact count, defined the way the site counts |

Each answer is JSON from `POST /ask` with `sql`, `definition`, `data_window` and `sources` ([API contract](docs/design.md#7-api-contract)).

## How it works

```mermaid
flowchart LR
    subgraph offline["Offline, run by hand"]
        src[("GitHub +<br/>Hacker News")] --> corpus[corpus] --> db[("metrics<br/>DuckDB")]
        corpus --> idx[("vector<br/>index")]
    end
    you(("you")) --> fe[frontend] --> agent[agent-api]
    agent -->|"fixed query<br/>or planned SQL"| db
    agent --> rag[rag-api] --> idx
    agent -.-> gemini["Gemini on<br/>Vertex AI"]
```

An offline pipeline collects GitHub and Hacker News data for 63 areas into a DuckDB metrics database and a search index of READMEs, release notes and Hacker News threads; each data release is versioned in Cloud Storage. Template questions (rankings by area or language, area counts) take the fast path: a fixed SQL query, then one model call. Every other question goes to the planner: retrieval, a model call that plans the answer, a read-only SQL guard, and a second call that writes it.

| Metric | Result | Scope |
|---|---|---|
| Retrieval Hit@5 | 67.2% hybrid (keyword alone: 17.6%) | 131-question development benchmark of 2026-11-21, not a production evaluation ([report](benchmark/evaluation/retrieval_ms4.md)) |
| Line coverage | agent 96.50%; every Python service above 95% | CI [run 148](https://github.com/KaijieZhang0831/AC215_FOMOsavior/actions/runs/49460288625) on the final `main` ([details](docs/testing.md)) |
| Scaling | 753 of 753 health checks answered | frontend 2 → 4 → 2 replicas on GKE ([log](docs/ms5_evidence/gke_scale_demo.txt)) |

## From interest to insight

<a href="docs/ms5_evidence/ui/live_trends_projection_desktop_dark.png"><img src="docs/ms5_evidence/ui/live_trends_projection_readme_dark.png" alt="The question trends page of the live app: a notice that the questions are demo data; a word cloud of the keywords of the past 7 days; the keyword 'scanner' followed with the projection on, showing 30 days of history, 7 days projected and a nominal 80% band; and the most-starred repositories for that keyword"></a>

The trends page shows which keywords and areas questions mention, beside the repositories they point to. For a followed keyword or area it projects the question count 1, 3 or 7 days ahead with simple exponential smoothing. The questions are simulated, and the page says so; the repository metrics are real. The projection is a prototype, tested only on that simulated data ([method and backtest](docs/design.md#projection-of-question-counts-prototype-added-after-the-showcase)).

## Deployment

The app runs on GKE Autopilot in the Google Cloud project set in [`infra/Pulumi.gke.yaml`](infra/Pulumi.gke.yaml). Pulumi creates the cluster and its keyless identities; one script does the rest. You need `gcloud` with the GKE auth plugin (after `gcloud auth login` and `gcloud auth application-default login`), `kubectl`, `pulumi`, `uv`, `git`, `curl` and owner rights on the project. **`deploy` creates resources that cost money.**

```bash
scripts/deploy_gke.sh check      # read-only: tools, login, project, data
scripts/deploy_gke.sh plan       # read-only: what deploy would create
scripts/deploy_gke.sh deploy     # cluster, images and app; about 12 minutes
```

A new cluster answers with the offline stand-in; `scripts/deploy_gke.sh llm vertex` switches to Gemini once the agent has Vertex AI access. GitHub Actions runs eleven test jobs on every pull request and push to `main`. Continuous deployment was built and verified by eight automatic rollouts, and is paused for the final submission: a push is tested, not deployed. Full guide: [docs/deployment.md](docs/deployment.md), with cost and [clean-up](docs/deployment.md#12-clean-up).

## Documentation & project information

| Topic | Where |
|---|---|
| Design, data flow, API | [docs/design.md](docs/design.md) |
| Deployment and operations | [docs/deployment.md](docs/deployment.md), [k8s/](k8s/README.md), [infra/](infra/README.md) |
| Tests and coverage | [docs/testing.md](docs/testing.md) |
| Retrieval and evaluation | [src/rag/](src/rag/README.md), [benchmark/](benchmark/README.md) |
| Training and the model gate | [src/training/](src/training/README.md), [promotion_gate.md](benchmark/evaluation/promotion_gate.md) |
| History of the milestones | [docs/project-history.md](docs/project-history.md) |

### AC215 evidence

[Milestone 5 requirements, item by item](docs/ms5_evidence/requirements.md) · [evidence files](docs/ms5_evidence/README.md) · [unit and integration tests](docs/testing.md) · [what is not tested](docs/testing.md#what-the-tests-do-not-run) · [Kubernetes and scaling](docs/deployment.md#9-scaling) · [CI/CD](docs/deployment.md#8-ci-and-continuous-deployment) · [ML workflow and model gate](benchmark/evaluation/promotion_gate.md) · [team contributions](docs/project-history.md#team-and-contributions)

### Known limitations

- The data is a snapshot: repository metrics through 2026-12-13, documents through 2026-10-28; nothing refreshes it automatically.
- Median response time on the deployed app, 2026-12-14: 22.1 s over 37 questions; fast path 9.25 s (20), planner 27.3 s (17) ([measured](src/agent/README.md#measured-in-production-2026-12-14)).
- The agent can be too willing to answer: some questions it should decline get a partial answer ([evaluation](benchmark/evaluation/over_refusal_worklog.md)).
- The question trends and projection use simulated questions.
- Retraining and model promotion are not automated end to end: a check and a gate decide, and a person applies the result.
- The live demo is plain HTTP on a temporary address; conversations and request limits reset when the agent restarts.

More, with owners: [k8s/README.md](k8s/README.md#known-limitations), [docs/deployment.md](docs/deployment.md#14-open-safety-items), [src/training/README.md](src/training/README.md#known-issues-and-limitations) (retraining, the model gate, the demand loop).

### Team

Who built what: [team and contributions](docs/project-history.md#team-and-contributions).
