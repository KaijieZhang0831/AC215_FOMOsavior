# Screenshots for the blog and the video (Milestone 5)

Every picture of Milestone 5 that suits the blog post or the video, with a caption ready to use and what the
picture must not be used to claim. Pictures 1 to 6 are of the real deployment on 2026-12-15; 7 to 14 are of a
local run with the fake LLM, and their captions say so. A file opens on GitHub from its link and can be
downloaded there for slides. Where a picture was cropped, the full screenshot is in [`original/`](original/).
How each picture was taken, with its commit and workflow run:
[`README.md`](README.md#screenshots-of-the-final-deployment-2026-12-15).

One order for the deployment part of the video: 4, 5 and 6 (it runs on GKE, and what a visitor sees), then 2, 1
and 3 (how a change gets there).

## The deployment (real, 2026-12-15)

### 1. [`github_actions_history.png`](github_actions_history.png)

- **Caption:** GitHub Actions after the final deployment: every push to `main` was tested (runs 142 to 147
  passed). Since continuous deployment was frozen on December 14, each automatic deploy run was skipped, and the
  rollouts to GKE were started by hand (deploy runs 21 and 24).
- **Video title:** CI on every push, rollouts by hand
- **Careful:** continuous deployment is frozen, not on. It rolled out eight pushes by itself on December 12 and
  13, in older runs that are not in the picture. The times in the picture are US Eastern.

### 2. [`github_tests_run_147.png`](github_tests_run_147.png)

- **Caption:** CI on `main` after the final deployment (tests run 147): lint, four Python test suites with a 70% coverage gate,
  the frontend tests, the image builds, two end-to-end jobs, the infrastructure tests and the whole app on a
  Kubernetes (kind) cluster. 11 of 11 jobs passed in 6 min 48 s.
- **Video title:** 11 of 11 CI jobs passed
- **Careful:** run 147 tested a documentation commit (`3c1dafa`) with the code of `a6be493`; the test counts and
  coverage of that code are from run 145 ([`../testing.md`](../testing.md)).

### 3. [`github_deploy_run_24.png`](github_deploy_run_24.png)

- **Caption:** The final rollout to Google Kubernetes Engine (deploy run 24, commit `a6be493`): the three
  services' new images rolled out, every Deployment ready, the public address unchanged and the real model
  (Gemini on Vertex AI) kept, in 5 min 37 s.
- **Video title:** Rolling out to GKE
- **Careful:** started by hand while continuous deployment was frozen; the switch was on for about ten seconds.

### 4. [`gke_workloads_console.png`](gke_workloads_console.png)

- **Caption:** FOMOsavior on GKE Autopilot: the three Deployments, `agent-api`, `frontend` (two replicas) and
  `rag-api`, all running and healthy.
- **Video title:** Running on GKE Autopilot
- **Careful:** this is the final state, not a scaling run. The scaling is shown by a log: frontend 2 -> 4 -> 2
  replicas with 753 of 753 requests answered ([`gke_scale_demo.txt`](gke_scale_demo.txt)).

### 5. [`ui/live_home_desktop_dark.png`](ui/live_home_desktop_dark.png)

- **Caption:** FOMOsavior, live: ask about open-source projects and trends; next to every answer are the SQL
  query, what was measured, the data window and the sources. Repo metrics through December 13, 2026.
- **Video title:** The live app
- **Careful:** the page only, no answer. The address is plain HTTP (http://35.237.93.38) and stops working
  when the cluster is torn down.

### 6. [`ui/live_trends_projection_desktop_dark.png`](ui/live_trends_projection_desktop_dark.png)

- **Caption:** Question trends with the optional projection, added after the showcase: simple exponential
  smoothing carries a keyword's rolling 7-day question count 7 days ahead, with a nominal 80% band. The question
  activity is simulated demo data, and the forecast is illustrative.
- **Video title:** Projection of question counts (simulated data)
- **Careful:** always say that the questions are simulated and that the forecast is not a prediction of real
  demand. Keywords get a band and areas do not (their backtest coverage was too low). The long-run mean had a
  lower backtest error; exponential smoothing was chosen because a projection must follow a change.
- The README shows [`ui/live_trends_projection_readme_dark.png`](ui/live_trends_projection_readme_dark.png), the
  same picture without the empty space at the bottom.

## A real answer with its evidence (replay of a saved production response, 2026-12-15)

[`ui/replay_answer_desktop_dark.png`](ui/replay_answer_desktop_dark.png) (also
[light](ui/replay_answer_desktop_light.png), and [the whole answer](ui/replay_answer_full_dark.png)); how they were
made: [the evidence index](README.md#the-answer-in-the-readme).

- **Caption:** A real answer from the deployed app (December 14, 2026) with its evidence beside it: the metric's
  definition, the dates of the metrics data and the SQL that produced the numbers. Replay of the saved production
  response in the live page; no question was asked again.
- **Video title:** Every answer shows its work
- **Careful:** keep the word "replay". The SQL is the agent's fixed query for this kind of question; Gemini wrote
  the sentences from the rows, in one call. The metrics run through 2026-12-13. The SQL box cuts long lines at this
  window width; the full SQL is in the evidence index.

## The page, local preview (fake LLM, 2026-12-14)

The same page from a local run. The agent answered with the offline fake LLM, so an answer's text is not
Gemini's; the repo metrics are those of the deployment's data release. Use these where the deployment has no
picture (the light theme, a phone, an answer), and keep "local preview" in the caption.

| # | Picture | Caption |
|---|---|---|
| 7 | [`ui/home_desktop_light.png`](ui/home_desktop_light.png) | The home page in the light theme (local preview). |
| 8 | [`ui/home_mobile_dark.png`](ui/home_mobile_dark.png) | The home page on a phone, 390 px wide (local preview). |
| 9 | [`ui/answer_desktop_dark.png`](ui/answer_desktop_dark.png) | An answer with its result table, and what it is based on beside it: the SQL query, the metric, the data window and the sources (local preview, fake LLM). |
| 10 | [`ui/answer_mobile_dark.png`](ui/answer_mobile_dark.png) | An answer on a phone; the table scrolls inside its frame (local preview, fake LLM). |
| 11 | [`ui/areas_desktop_dark.png`](ui/areas_desktop_dark.png) | Browse areas: the tracked areas by category (local preview). |
| 12 | [`ui/trends_desktop_dark.png`](ui/trends_desktop_dark.png) | Question trends: the ranked view and the word followed (local preview, simulated questions). |
| 13 | [`ui/trends_mobile_light.png`](ui/trends_mobile_light.png) | Question trends on a phone, light theme (local preview, simulated questions). |
| 14 | [`ui/trends_projection_mobile_light.png`](ui/trends_projection_mobile_light.png) | The projection on a phone, light theme (local preview, simulated questions). |

[`ui/home_desktop_dark.png`](ui/home_desktop_dark.png) and
[`ui/trends_projection_desktop_dark.png`](ui/trends_projection_desktop_dark.png) show the same views as 5 and 6;
use 5 and 6, which are of the deployment.

## Other pictures

- **QR code:** [`fomosavior_qr.png`](../../slides_n_screenshots/fomosavior_qr.png)
  ([SVG](../../slides_n_screenshots/fomosavior_qr.svg)) leads to http://35.237.93.38. Caption: "Scan to open
  FOMOsavior." It works only while the cluster exists.
- **Architecture on Kubernetes:** the diagram in [`deployment.md` section 1](../deployment.md#1-architecture)
  and the CI/CD flow in [section 8](../deployment.md#8-ci-and-continuous-deployment) are Mermaid charts that
  GitHub draws; there is no image file, so take a screenshot of the rendered page. The diagrams in
  [`img/`](../../img/) are the architecture of Milestone 4 (Cloud Run), not this deployment.

## Numbers that go with the pictures

| Number | Recorded in |
|---|---|
| One command deployed the app to a new GKE Autopilot cluster in 12 minutes; Pulumi created 22 resources in 4 min 52 s | [`gke_deploy.txt`](gke_deploy.txt) |
| Scaling on GKE: frontend 2 -> 4 -> 2 replicas, 753 of 753 requests answered | [`gke_scale_demo.txt`](gke_scale_demo.txt) |
| CI: 11 jobs on every push to `main` and every pull request, a 70% coverage gate; the final code: agent 96.50%, rag 96.69%, training 95.07%, corpus 95.23%, infrastructure 100%; 45 browser tests | [`../testing.md`](../testing.md) |
| CD: eight pushes rolled out with no person in between (December 12 and 13), about ten minutes from push to verified app; frozen since 2026-12-14 01:52 UTC, then three rollouts by hand | [`../deployment.md`](../deployment.md#8-ci-and-continuous-deployment) |
| No key anywhere: GitHub signs in with its OIDC token, the pods with Workload Identity | [`../deployment.md`](../deployment.md#6-identities-and-permissions) |
| The real model, `gemini-3.8-flash` on Vertex AI, answers since 2026-12-13; the final rollout and its checks made 0 model calls | [`gke_final_rollout.txt`](gke_final_rollout.txt) |
| Projection backtest on simulated questions: error of the next 7 days' total 6.302 (naive) -> 2.680 (exponential smoothing); the long-run mean was lower (2.360); band coverage at worst 0.795 for keywords, 0.694 for areas (so no band) | [`projection_backtest.txt`](projection_backtest.txt) |
