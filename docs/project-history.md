> This is the full project history: the README of Milestones 2 to 5 as it stood on 2026-12-15, kept word for word (only its links were adjusted for this folder). The short guide is the [README](../README.md).

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: light)" srcset="../src/frontend/public/logo/fomosavior_logo_pill_eyes_dark_bg.svg">
    <img src="../src/frontend/public/logo/fomosavior_logo_pill_eyes.svg" alt="FOMOsavior logo" width="360">
  </picture>
</p>

# FOMOsavior

**Know what's actually trending before you jump in.**


An agent that answers "what is hot in area X, and is project Y still alive?" with verifiable results over GitHub and
Hacker News data it collects itself. Vague metrics ("popular", "active") get a stated definition or a
clarifying question; every answer carries the SQL it ran, the time window and the documents it cited; when the data
cannot answer, it says so.

Team: Zun Cao, Monica Liu, Zihan Su, Yixuan Xin, Kaijie Zhang · AC215 Fall 2026 · Milestone 5 is on `main`
(Milestone 4: `milestone4`, Milestone 3: `milestone3`, Milestone 2: `milestone2`)

- **Kubernetes deployment (Milestone 5): [`docs/deployment.md`](../docs/deployment.md)**. The app on Kubernetes
  (locally and on GKE), one-command deployment, infrastructure as code, CI and continuous deployment, scaling,
  cost and clean-up. What is done and what is not: [Milestone 5](#milestone-5-kubernetes-cicd-and-one-command-deployment).
- **Application design (Milestone 4): [`docs/design.md`](../docs/design.md)**. UI mock-ups and user flows, solution and
  technical architecture, data flow and sequence diagrams, the API contract, code organization, local startup,
  tests and CI, limitations.
- Try the app on your machine with one command and no credentials: [Run it](#run-it-one-command)
- What Milestone 4 added and where it is: [Milestone 4](#milestone-4-what-was-added-and-where-it-is)
- The two addresses below are the Cloud Run deployment of Milestones 3 and 4. It runs the code of November 21,
  without the request limits added since, and it is **not** the Milestone 5 address: that one is the
  Kubernetes deployment's, http://35.237.93.38 (plain HTTP, running since 2026-12-12), which the team's QR
  code for the showcase leads to ([status](#milestone-5-kubernetes-cicd-and-one-command-deployment)).
- Web app (Cloud Run, public): https://fomo-frontend-ob5msenqia-ue.a.run.app
- API (Cloud Run, public): https://fomo-agent-api-ob5msenqia-ue.a.run.app, interactive docs at
  [`/docs`](https://fomo-agent-api-ob5msenqia-ue.a.run.app/docs), status at
  [`/health`](https://fomo-agent-api-ob5msenqia-ue.a.run.app/health). It scales to zero when idle, so the first
  request after a while takes 10–30 s.
- **Gemini access of the Cloud Run deployment (status on 2026-11-30).** Google restricted Gemini access for the team's cloud project on
  2026-11-21, shortly after the retrieval evaluation of that day
  ([note](../benchmark/evaluation/retrieval_ms4.md#end-to-end-85-test-questions)): every model call returned `403`
  and the deployed app could not answer. Access was reported restored on 2026-11-24, but **a manual test of the
  live Cloud Run app on 2026-11-30 returned a policy-related `403 PERMISSION_DENIED`**, so the deployed app may
  not answer today. The cause remains unconfirmed: Google has not said what triggers the restrictions
  ([known limitations](#milestone-4-known-limitations)). The local demo and the automated tests use a fake LLM,
  so they pass with or without Gemini access and say nothing about it. The Milestone 5 deployment on GKE has
  answered with `gemini-3.8-flash` on Vertex AI since 2026-12-13
  ([status](#milestone-5-kubernetes-cicd-and-one-command-deployment)).
- Training runs tracked in W&B (project `fomosavior`), pipeline runs, tuning results and scores:
  [Milestone 3 runs](#milestone-3-runs-evidence-and-results)
- The deployed service answering a request (curl and the web app): [Deploy to Cloud Run](#deploy-to-cloud-run-milestone-3)
- Every course deliverable of Milestone 3 and where it is: [Milestone 3 deliverables, item by item](#milestone-3-deliverables-item-by-item)

## Milestone 5: Kubernetes, CI/CD and one-command deployment

Milestone 4 left one application that starts with one command on a laptop and is deployed to Cloud Run by
hand. Milestone 5 puts the same three images on Kubernetes, makes the deployment one command with a read-only
rehearsal, and extends the pipeline from "test" to "test, then deploy". This section covers the
infrastructure part; the full guide is [`docs/deployment.md`](../docs/deployment.md).

> **Final state (2026-12-15): the app runs on GKE with the code of `main` at `a6be493`, and continuous
> deployment is frozen.** That commit, the merge of pull request 39 (the trends page's projection), was rolled
> out by `deploy` run 24, started by hand on 2026-12-15 at 02:45 UTC after the 11 jobs of `tests` run 145 had
> passed ([record](../docs/ms5_evidence/gke_final_rollout.txt)). Before it the cluster ran `ce23e75` (the agent's
> fixed queries, run 21) and `6b7514c` (the final integration, run 19, with the switch to data release
> `v3-20261213-d8896748`), both rolled out by hand on 2026-12-14. From 2026-12-12 09:38 UTC to 2026-12-14
> 01:52 UTC every push to `main` whose tests passed was rolled out by itself (eight pushes); since then the
> repository variable `GKE_DEPLOY_ENABLED` is `false`, so a push is tested and its deploy run is skipped. For
> each rollout by hand the variable was `true` for about ten seconds, until the job had started
> ([how](../docs/deployment.md#8-ci-and-continuous-deployment)).
>
> **How it got there (2026-12-12).** One run of
> `scripts/deploy_gke.sh deploy` created an Autopilot cluster in the team's project and deployed the app in 12
> minutes; it is verified there (the real data and the whole vector index, scaling 2 -> 4 -> 2 with every
> request answered). From 09:38 UTC continuous deployment was on: by 10:36 UTC three pushes had been rolled
> out with no person in between, about ten minutes from push to verified app. During the first two rolling
> updates every request from outside was answered (measured); the third was not watched. In the half hour
> after it the cluster's autoscaler deleted and restarted the one `agent-api` pod three times (known from the
> cluster's events; no probe was running then, so no failed request was measured), and `agent-api` and
> `rag-api` have disruption budgets since, which the autoscaler was seen to respect on GKE that day
> ([what was seen](../docs/deployment.md#10-what-was-tested-where)).
> **It answers with the real Gemini model** (`gemini-3.8-flash` on Vertex AI, never fine-tuned: the tuned
> candidate of Milestone 3 did not beat it, so it was kept), since the cluster was switched for the showcase. Until then it answered with the offline
> fake LLM, and the GKE evidence files of 2026-12-12 are from that time. Its address is
> http://35.237.93.38 (plain HTTP, no domain), and the QR code for the showcase
> ([`fomosavior_qr.png`](../slides_n_screenshots/fomosavior_qr.png)) leads to it. The address is the frontend
> Service's load balancer's own and is not reserved: it stays while that Service exists and would change if
> the Service were deleted and created again. The indexed content was reviewed on 2026-12-12
> ([result](../src/rag/README.md#review-of-the-indexed-content)). The cluster costs money while it
> exists and is to be torn down after the showcase. Where a line says "local", read it as that and no more.

| What | Where | Verified |
|---|---|---|
| Kubernetes manifests: three Deployments, the frontend as the only public entry and as the proxy for the API, network policies, probes that wait for the data | [`k8s/`](../k8s/) ([README](../k8s/README.md)) | on a local cluster (kind, Kubernetes 1.35 to 1.37), and on GKE since 2026-12-12 ([workloads](../docs/ms5_evidence/gke_workloads.txt), [identities and network policies](../docs/ms5_evidence/gke_safety.txt)) |
| The cluster and its identities as code (Pulumi): GKE Autopilot, Workload Identity, no keys | [`infra/`](../infra/) ([README](../infra/README.md)) | tests against mocks; `pulumi preview` with the network closed, and once with the project's credentials against an empty state (22 to create, no error). Applied on 2026-12-12: 22 created in 4 min 52 s, nothing that existed was replaced ([what it added](../docs/ms5_evidence/gke_resources.txt)) |
| One command: `scripts/deploy_gke.sh check`, `plan`, `deploy`, and `destroy` | [`scripts/deploy_gke.sh`](../scripts/deploy_gke.sh) | 96 tests against stand-ins of gcloud, kubectl and pulumi; `check`, `plan`, `deploy`, `verify` and `scale-demo` run against the project on 2026-12-12 ([the deployment's output](../docs/ms5_evidence/gke_deploy.txt)), and `rollout` by the deploy workflow. `destroy` has not been run for real |
| The same deployment on your machine | [`scripts/k8s_local.sh`](../scripts/k8s_local.sh) | run: [evidence](../docs/ms5_evidence/) |
| CI: 70% coverage gate, infrastructure tests, the app on a Kubernetes cluster in every pull request | [`.github/workflows/test.yml`](../.github/workflows/test.yml) | on GitHub: runs 112 to 117 (2026-12-12) passed all eleven jobs, the two new ones included, and so did run 145 for the final `main` (`a6be493`). Run 111, the first, had failed one check of `kubernetes` ([what it found](../docs/testing.md#results)) |
| Continuous deployment: a push to `main` whose tests pass is built and rolled out to the cluster, with no key stored anywhere | [`.github/workflows/deploy.yml`](../.github/workflows/deploy.yml) | **on from 2026-12-12 09:38 to 2026-12-14 01:52 UTC, frozen since** (then by hand only: runs 19, 21 and 24; [the last](../docs/ms5_evidence/gke_final_rollout.txt)): by 10:36 UTC on 2026-12-12 `deploy` runs 5, 7 and 8 had rolled out commits `54d2376`, `bf2cd05` and `40ea66a` (sign-in with GitHub's OIDC token, three images, rolling update, 11 of 11 checks, 4 to 5 minutes each); after each the pods ran the digests the job had pushed; an old run rolled out nothing; a run by hand worked ([how](../docs/deployment.md#8-ci-and-continuous-deployment), [first run](../docs/ms5_evidence/cd_first_run.txt), [the cluster after](../docs/ms5_evidence/cd_cluster.txt), [third run and the half hour after it](../docs/ms5_evidence/cd_third_run.txt)) |
| Scaling: frontend replicas up and down with requests running | `scripts/k8s_local.sh scale-demo`, `scripts/deploy_gke.sh scale-demo` | local: 1 -> 3 -> 1, every request answered ([output](../docs/ms5_evidence/local_scale_demo.txt)). GKE: 2 -> 4 -> 2, 753 of 753 requests answered ([output](../docs/ms5_evidence/gke_scale_demo.txt)) |
| Coverage and what is not tested | [`docs/testing.md`](../docs/testing.md) | measured on this branch |

Screenshots of the final state (2026-12-15): the Actions page with the skipped and the hand-started deploy runs,
`tests` run 147, `deploy` run 24, the console's Workloads page and the live pages
([evidence](../docs/ms5_evidence/README.md#screenshots-of-the-final-deployment-2026-12-15)).

**The model is off unless someone switches it on.** For the showcase the team switched it on: the cluster
answers with `gemini-3.8-flash`, which was never fine-tuned, and no tuned model (`LLM_ANSWER_MODEL` is not set). A new cluster answers with the offline fake LLM. The
setting lives in the cluster, not in a file, so no merge and no redeployment can change it; switching the
real model on takes a reviewed change to the agent's permissions and one explicit command that asks for
confirmation, and `scripts/deploy_gke.sh llm fake` stops every model call again
([how](../docs/deployment.md#7-which-model-answers)). No fine-tuning, benchmark run or model call is part of
any script or workflow added here.

### Try it

```bash
# the app on a Kubernetes cluster on your machine: Docker, kind and kubectl; no credentials
scripts/k8s_local.sh up && scripts/k8s_local.sh test      # then http://127.0.0.1:8080
scripts/k8s_local.sh scale-demo                           # frontend 1 -> 3 -> 1 with requests running
scripts/k8s_local.sh down

# GKE, in the team's project (gcloud logged in; plan and deploy also need pulumi)
scripts/deploy_gke.sh check        # read-only: is everything in place?
scripts/deploy_gke.sh plan         # read-only: what would be created?
scripts/deploy_gke.sh deploy       # creates the cluster and deploys; asks first, costs money
scripts/deploy_gke.sh destroy      # removes what deploy created, and nothing that existed before
```

### The page for the showcase

The web page was redesigned for the showcase (2026-12-14): "Escape the hype. Find the signal." over a static pixel
field, the team's logo and its animated face inside the question field, a dark and a light theme with one accent,
content up to 1240 px wide on a desktop, one column on a phone with the question field on the first screen,
example chips that only fill the field, "Every answer shows its work.", the 63 tracked areas as category tabs
with a search over all of them, and the question-trends page (a ranked view, the word followed, its repos) in the
same look. It states which data it shows: repo metrics through 2026-12-13
(data release `v3-20261213-d8896748`), and project documents from the reviewed snapshot of 2026-10-28, which was
not refreshed with the metrics. The trends page is drawn from a simulated sample of questions and says so.

**Faster and correct answers to area questions (agent, 2026-12-14).** Questions of the homepage's Rising chips
and the Browse areas list ("Which <area or language> projects gained the most stars in the past 30 days?", "How
many repositories are tracked in the <area> area?") now run the website's own SQL and make one model call
instead of two, the planner sees each area's name and description, and a question's model calls end within 75 s.
Measured once each on the live app with the real model: the AI agents ranking took 134.6 s and ended in an error
before, 8.95 s after; the AI agents count took 37.0 s and was wrong (92) before, 4.24 s and right (57) after
([details](../src/agent/README.md#measured-in-production-2026-12-14)).

**Projection of question counts (forecasting prototype, built after the showcase).** In response to the
professor's feedback at the live showcase, the trends page gained an optional projection, added afterwards and not
part of the demonstration: a switch, off by default, that carries a followed keyword's or area's rolling question
count 1, 3 or 7 days ahead.
- The question activity is simulated. The repository metrics on the page are real, but they are not inputs to the
  projection.
- The method is simple exponential smoothing, computed when the page is written: zero LLM calls.
- In a rolling-origin backtest on the simulated activity, it reduced the mean absolute error of the next-7-days
  total from 6.302 questions (naive forecast: repeat the last 24 hours) to 2.680.
- The long-run mean of all observed days had a lower error at every horizon. SES was selected because the
  projection must respond to recent change, a product decision made after that backtest.
- A nominal 80% band appears only where the backtest's coverage supported it (keywords, not areas).
- Real-world predictive accuracy remains unvalidated.

Details: [design](../docs/design.md#projection-of-question-counts-prototype-added-after-the-showcase).

<table>
<tr>
<td width="62%"><img src="../docs/ms5_evidence/ui/home_desktop_dark.png" alt="The redesigned home page, dark theme, local preview with the fake LLM"></td>
<td width="38%"><img src="../docs/ms5_evidence/ui/home_mobile_dark.png" alt="The redesigned home page on a 390 px phone, local preview with the fake LLM"></td>
</tr>
<tr>
<td align="center"><b>Local preview — Fake LLM.</b> Home page at 1440 px, dark theme</td>
<td align="center"><b>Local preview — Fake LLM.</b> The same page on a 390 px phone</td>
</tr>
</table>

These are screenshots of a local run (fake LLM, data release as above, keyword search over the reviewed
documents), not of the cluster: [more of them and how they were made](../docs/ms5_evidence/README.md#the-page-for-the-showcase-local-preview)
· [how the page is built](../src/frontend/README.md#design) · [the same pages on the cluster](../docs/ms5_evidence/README.md#screenshots-of-the-final-deployment-2026-12-15).

### Milestone 5 requirements, item by item

Requirements as the [course page](https://harvard-iacs.github.io/2026-AC215/milestone5/) states them, read
again on 2026-12-11. Pulumi and the one-command deployment are not on that page: they are engineering the
team chose to add, after the Milestone 4 review asked why deploying took several commands.

| # | Requirement | Owner | Implementation | Evidence | Status | Remaining |
|---|---|---|---|---|---|---|
| 1 | Deploy the application to a Kubernetes cluster | Zun (first manifests: Monica) | [`k8s/`](../k8s/), [`infra/`](../infra/), [`scripts/deploy_gke.sh`](../scripts/deploy_gke.sh) | GKE: [`gke_deploy.txt`](../docs/ms5_evidence/gke_deploy.txt), [`gke_workloads.txt`](../docs/ms5_evidence/gke_workloads.txt), [`gke_verify.txt`](../docs/ms5_evidence/gke_verify.txt); local cluster: [`docs/ms5_evidence/`](../docs/ms5_evidence/) | IMPLEMENTED; VERIFIED LOCALLY AND ON GKE (2026-12-12, with the fake LLM; since 2026-12-13 with `gemini-3.8-flash`; final rollout of `a6be493` on 2026-12-15: [record](../docs/ms5_evidence/gke_final_rollout.txt)) | tear-down after the showcase (`destroy`) |
| 2 | Demonstrate scaling by hand; commands and screenshots or logs | Zun | `scale-demo` in both scripts; commands in [`docs/deployment.md`](../docs/deployment.md#9-scaling) | [`gke_scale_demo.txt`](../docs/ms5_evidence/gke_scale_demo.txt), [`local_scale_demo.txt`](../docs/ms5_evidence/local_scale_demo.txt); the console's Workloads page after the final rollout ([screenshot](../docs/ms5_evidence/gke_workloads_console.png), not taken during a scaling run) | IMPLEMENTED; VERIFIED LOCALLY AND ON GKE (logs) | none |
| 3 | Unit tests across every container | all; workflow: Zun | jobs `test` (corpus, rag, agent, training), `frontend`, `infra` | [`docs/testing.md`](../docs/testing.md); GitHub runs 112 and 145 (the final `main`) | IMPLEMENTED; VERIFIED LOCALLY AND ON GITHUB | none |
| 4 | Integration tests across the exposed API on every pull request | Zun, Ivy | jobs `e2e`, `e2e-retrieval` (docker compose) and `kubernetes` (kind) | [`local_test.txt`](../docs/ms5_evidence/local_test.txt), [`local_playwright.txt`](../docs/ms5_evidence/local_playwright.txt); GitHub runs 112 and 145 (the final `main`) | IMPLEMENTED; VERIFIED LOCALLY AND ON GITHUB | none (the first run on GitHub found a fault in the checks' timing: [`docs/testing.md`](../docs/testing.md#results)) |
| 5 | Deploy to the cluster when changes are merged into `main` | Zun | [`.github/workflows/deploy.yml`](../.github/workflows/deploy.yml), [`scripts/deploy_gke.sh rollout`](../scripts/deploy_gke.sh) | [`cd_first_run.txt`](../docs/ms5_evidence/cd_first_run.txt), [`cd_second_run.txt`](../docs/ms5_evidence/cd_second_run.txt), [`cd_cluster.txt`](../docs/ms5_evidence/cd_cluster.txt), [`cd_guards.txt`](../docs/ms5_evidence/cd_guards.txt), [`cd_third_run.txt`](../docs/ms5_evidence/cd_third_run.txt); GitHub runs 115 to 117 (`tests`), 5, 7 and 8 (`deploy`); 19, 21 and 24 (`deploy` by hand, [the last](../docs/ms5_evidence/gke_final_rollout.txt)); screenshots of [the Actions page](../docs/ms5_evidence/github_actions_history.png) and of [run 24](../docs/ms5_evidence/github_deploy_run_24.png) | IMPLEMENTED; VERIFIED ON GITHUB AND GKE (2026-12-12: three pushes rolled out automatically by 10:36 UTC, with the fake LLM; eight by 2026-12-13). FROZEN since 2026-12-14 01:52 UTC (`GKE_DEPLOY_ENABLED=false`): a push is tested, not rolled out | a failed rollout and the way back have not been tried on GKE; while the switch is on, no reviewer stands between a push and the public app ([limits](../docs/deployment.md#limits-to-know)) |
| 6 | At least 70% line coverage of the API and backend | all; gate: Zun | `--cov-fail-under=70` in job `test` | [`docs/testing.md`](../docs/testing.md); GitHub runs 112 and 145 (the final `main`) | IMPLEMENTED; VERIFIED LOCALLY AND ON GITHUB | none |
| 7 | Document what functions and modules lack testing | Zun, with each service's owner | [`docs/testing.md`](../docs/testing.md) | the list itself | IMPLEMENTED AND VERIFIED LOCALLY | owners to confirm their parts (`src/rag` and the content filter: measured again and confirmed on 2026-12-12, the `src/agent` row once more on 2026-12-13, Monica) |
| 8 | ML workflow: data preprocessing in the pipeline | Jacky | `build_data` step, [`src/training/training/pipeline.py`](../src/training/training/pipeline.py) | [Milestone 3 runs](#milestone-3-runs-evidence-and-results) | TEAMMATE DEPENDENCY: built in Milestone 3, not run again | see 11 |
| 9 | ML workflow: model training | Jacky | `tune` step (Vertex AI tuning job) | Milestone 3 runs of 2026-11-11 and 2026-11-12 | TEAMMATE DEPENDENCY: historical runs; no new fine-tuning by decision | REQUIRES INSTRUCTOR APPROVAL: is evidence of the earlier real runs plus an offline rehearsal enough? |
| 10 | ML workflow: evaluation | Jacky | `evaluate` step; `agent evaluate` with the circuit breaker and the caps of December 11 | reports in [`benchmark/evaluation/`](../benchmark/evaluation/) | TEAMMATE DEPENDENCY: historical runs; no new evaluation with a real model | as 9 |
| 11 | Automated retraining and deployment, triggered by new data or code | Ivy | `python -m training.retrain check`: rebuilds the tuning files offline and compares their sha256 with the last run's ([`last_tuning.json`](../benchmark/evaluation/last_tuning.json)); new data or a changed prompt makes retraining due and prints the plan ([how](../benchmark/evaluation/promotion_gate.md#automated-retraining-and-the-deployment-decision-milestone-5)) | [`local_retrain.txt`](../docs/ms5_evidence/local_retrain.txt): retraining is due since commit `0d1a0ff`; its tests | IMPLEMENTED AS OFFLINE CHANGE DETECTION; VERIFIED LOCALLY. NOT triggered by CI/CD: a person runs the check and decides; no workflow starts training or evaluation, by the team's rules | an authorised run of the plan, if the team decides to retrain |
| 12 | Only models that meet the thresholds are deployed; metrics and thresholds documented | Ivy, Jacky | [`gate.py`](../src/training/training/gate.py) (five criteria; behaviour pooled over runs), `python -m training.retrain decide` writes the decision and exits 0 only to promote; metrics and thresholds in [`promotion_gate.md`](../benchmark/evaluation/promotion_gate.md) | [`local_retrain.txt`](../docs/ms5_evidence/local_retrain.txt); its tests; the Milestone 3 result (the tuned model did not beat the base model, so the base model serves) | IMPLEMENTED AS A DECISION; VERIFIED LOCALLY. The gate writes promote or keep and the model setting to apply; it is NOT connected to automatic deployment. Criterion 2 is pooled over runs since Milestone 5. Decision unchanged: keep the base model, which GKE serves (`gemini-3.8-flash`) | a person applies a decision to the cluster's model setting (`LLM_ANSWER_MODEL`); no automatic step |
| 13 | The app is hosted on GCP or AWS and reachable at a public URL | Zun, Ivy | the frontend Service's address on GKE | [`gke_verify.txt`](../docs/ms5_evidence/gke_verify.txt) | IMPLEMENTED: http://35.237.93.38, reachable over HTTP since 2026-12-12; answered with the fake LLM until the switch for the showcase, now with the real base model `gemini-3.8-flash`. The showcase's QR code leads to it (item 14) | a domain if HTTPS is wanted; the address is the load balancer's own, not a reserved one. The indexed content was reviewed on 2026-12-12 (Monica): 397 of 139,307 chunks are withheld by the content filter ([result](../src/rag/README.md#review-of-the-indexed-content), [report](../docs/ms5_evidence/index_audit.json)) |
| 14 | QR code to the application | Ivy | [`fomosavior_qr.png`](../slides_n_screenshots/fomosavior_qr.png), [`.svg`](../slides_n_screenshots/fomosavior_qr.svg) | decoded on 2026-12-14: both files hold `http://35.237.93.38` | IMPLEMENTED: the code leads to the address of item 13 | it has to be made again if that address changes (the Service created anew, or a domain) |
| 15 | README: prerequisites, setup, deployment, usage, known issues | all | this file, [`docs/deployment.md`](../docs/deployment.md), [`k8s/README.md`](../k8s/README.md) | | PARTIALLY IMPLEMENTED: the infrastructure part is written, and the retrieval part ([`src/rag/README.md`](../src/rag/README.md#milestone-5-retrieval-on-kubernetes-and-a-review-of-what-is-indexed)) | the other owners' parts; the address |
| 16 | Six-minute video | team | | | TEAMMATE DEPENDENCY | |
| 17 | Blog post, 600 to 800 words | team | | | TEAMMATE DEPENDENCY | |
| 18 | Self and peer review forms | each member | | | TEAMMATE DEPENDENCY | |

Known limitations of the Kubernetes deployment are listed in [`k8s/README.md`](../k8s/README.md#known-limitations),
and the safety items that are still open, with their owners, in
[`docs/deployment.md`](../docs/deployment.md#14-open-safety-items).

## Milestone 4: what was added and where it is

Milestones 2 and 3 built the parts of FOMOsavior: the data pipeline, the vector index, the agent and its API, the
web page, fine-tuning on Vertex AI, and the Cloud Run deployment with its monitoring. Milestone 4 connects those
parts into one application, documents its design, starts it with one command and tests it automatically.

- **Frontend and backend integrated.** The React page calls `POST /ask` on the FastAPI agent, and browser tests
  drive the page against the running containers.
- **Retrieval connected to the agent.** The retrieval service `rag-api` is part of the default local stack, and
  the Cloud Run agent was configured for hybrid retrieval (keyword plus vector search) on 2026-11-21.
- **Application design documented.** [`docs/design.md`](../docs/design.md): UI mock-ups and user flows, solution and
  technical architecture, data flow, sequence diagrams and the API contract.
- **One-command start in Docker.** `./scripts/run_all.sh --demo` needs only Docker and no credentials;
  `./scripts/run_all.sh` runs the whole pipeline and the stack.
- **Continuous integration.** One GitHub Actions workflow lints, tests, builds every image and runs two
  end-to-end jobs on every pull request and every push to the milestone branches. It does not deploy.
- **Unit, integration and end-to-end tests.** 499 Python tests in four suites, 21 frontend tests, 6 browser tests
  and a retrieval check of 5 steps. None of them needs credentials or a real model.
- **Coverage above the required 50%.** Line coverage is 95.73% for the API and backend (`src/agent`) and between
  93.11% and 96.18% for the other three Python suites.
- **Safer evaluation.** A benchmark run now stops at the first `403` from the model instead of sending the rest
  of its questions ([Evaluation safety](#evaluation-safety-a-refused-model-stops-the-run)).

Deployment to Cloud Run is still started by hand; continuous deployment is planned for Milestone 5.

In this section: [the web application](#the-working-web-application) ·
[architecture](#application-architecture-milestone-4) · [one-command demo](#one-command-local-demo) ·
[CI and tests](#ci-and-automated-testing) · [deliverables](#milestone-4-deliverables-item-by-item) ·
[known limitations](#milestone-4-known-limitations)

### The working web application

FOMOsavior is one web page in front of an agent API. A question goes through these steps:

1. The user types a question into the page and presses **Ask**.
2. The React page sends it to the FastAPI agent as `POST /ask`.
3. The agent retrieves the documents closest to the question (READMEs, release notes, Hacker News threads) and
   gets the numbers from the structured metrics in a DuckDB file, with SQL that a guard checks and that runs
   read-only.
4. Gemini (`gemini-3.8-flash` on Vertex AI) makes the model calls: it plans the query and writes that SQL, and
   it writes the answer from the result rows and the retrieved text. In the local demo a fake LLM takes its
   place.
5. The page shows the answer and, where they apply, the result table, the SQL, the metric definition, the data
   window and links to the sources. A vague question gets one clarifying question, and a question the data
   cannot answer gets a refusal.

| Deployed on Cloud Run | Address |
|---|---|
| Web app (`fomo-frontend`) | https://fomo-frontend-ob5msenqia-ue.a.run.app |
| Agent API (`fomo-agent-api`) | https://fomo-agent-api-ob5msenqia-ue.a.run.app, interactive docs at [`/docs`](https://fomo-agent-api-ob5msenqia-ue.a.run.app/docs) |
| Retrieval API (`fomo-rag-api`, added in Milestone 4) | https://fomo-rag-api-ob5msenqia-ue.a.run.app |

**The deployed app may not answer today.** Its answers depend on Gemini access for the team's cloud project,
which Google has restricted more than once. On 2026-11-30 a manual test of the deployed app returned
`403 PERMISSION_DENIED` ([known limitations](#milestone-4-known-limitations)). The screenshot below is therefore
evidence that the deployment worked on 2026-11-21, not of its state today.

<p align="center"><img src="../docs/ms4_evidence/app_hybrid_answer.png" alt="The deployed web app answering from retrieved release notes with Gemini, 2026-11-21" width="760"><br>
<b>Cloud Run deployment, Gemini and hybrid retrieval: historical evidence from 2026-11-21</b></p>

In this screenshot the deployed web app answers "What changed in recent ollama releases?" with `gemini-3.8-flash`
in 14.5 seconds. The answer is written from three retrieved ollama release notes, which the page links under
Sources. The screenshot was added with the commit that records the retrieval service being connected to the
deployed agent (`764994a`); it is cropped to the question, the answer and the evidence panel.

<table>
<tr>
<td width="50%"><img src="../docs/ms4_evidence/demo_answer.png" alt="Local demo with the fake LLM and synthetic data: an answer with its result table"></td>
<td width="50%"><img src="../docs/ms4_evidence/demo_sources.png" alt="Local demo with the fake LLM and synthetic data: an answer from a README, with its source"></td>
</tr>
<tr>
<td align="center"><b>Local Demo — Fake LLM / Synthetic Data.</b> An answer with its result table; the evidence panel shows the definition, the data window and the latency</td>
<td align="center"><b>Local Demo — Fake LLM / Synthetic Data.</b> "What is uv?" answered from a sample README, with its source linked</td>
</tr>
</table>

The two screenshots above are the credential-free demo ([below](#one-command-local-demo)), not the deployment.
The model is the offline fake LLM (its answers start with `[fake LLM]`, and the latency line reads `fake`) and
the data is synthetic. They show the page, the API, the SQL guard, the database and the source display working
together. They are not evidence of answer quality: the fake LLM runs one fixed query, the five repositories with
the most stars in total, for every metrics question. The table on the left is therefore not a ranking of Rust
databases by stars gained, and it even lists a Python packaging project. Both images are cropped to the page:
only empty page background was cut, and the full screenshots are in
[`docs/ms4_evidence/original/`](../docs/ms4_evidence/original/).

### Application architecture (Milestone 4)

The diagram is the solution architecture of Milestone 4 (docker compose and Cloud Run), the same as Figure 5 of
[`docs/design.md`](../docs/design.md#solution-architecture-diagram). Two halves meet in three data files. On
Kubernetes (Milestone 5) the same three images run behind the frontend's proxy:
[`docs/deployment.md`](../docs/deployment.md#1-architecture).

- **Online, for every question (blue).** The browser loads the React page from `frontend` and sends `POST /ask`
  to `agent-api` (FastAPI). The agent retrieves text through `rag-api` (FastAPI over a Chroma store), runs
  guarded SQL on the DuckDB metrics database and calls Gemini.
- **Offline, in batches (grey).** The corpus pipeline collects GitHub and Hacker News data every day and writes
  the cleaned documents and the metrics database. `rag index` embeds the documents into the Chroma store.
- Yellow: the data files that connect the two halves. Purple: services outside the repository. A dashed arrow
  is a path that only some configurations use.

```mermaid
flowchart LR
    classDef runtime fill:#dbeafe,stroke:#2563eb,color:#111827
    classDef store fill:#fde68a,stroke:#d97706,color:#111827
    classDef offline fill:#e5e7eb,stroke:#6b7280,color:#111827
    classDef external fill:#ede9fe,stroke:#7c3aed,color:#111827
    classDef person fill:#d1fae5,stroke:#059669,color:#111827

    U(["User's browser<br/>runs the React page"]):::person

    subgraph RUNTIME ["Runtime: containers that serve a question"]
        FE["frontend<br/>nginx with the built page<br/>host port 3000"]:::runtime
        subgraph API ["agent-api: FastAPI, port 8000"]
            WF["agent workflow<br/>retrieve, plan,<br/>guarded SQL, answer,<br/>session memory"]:::runtime
            RET["retriever, set by FOMO_RETRIEVER<br/>http: vector search<br/>hybrid: keyword + vector, merged by rank<br/>corpus: keyword search<br/>fake: sample chunks"]:::runtime
        end
        RAG["rag-api: FastAPI, port 8001<br/>Chroma store + MiniLM embeddings"]:::runtime
    end

    subgraph SRC ["External services: data sources"]
        GH["GitHub API"]:::external
        HN["Hacker News APIs"]:::external
    end

    subgraph OFFLINE ["Offline data preparation: batch"]
        CORPUS["corpus pipeline, daily on the VM<br/>select, ingest, process,<br/>publish, verify"]:::offline
        IDX["rag index, on request<br/>chunk, embed, store"]:::offline
    end

    subgraph FILES ["Data files, under data/"]
        DB[("fomo.duckdb<br/>metrics tables and views,<br/>opened read-only")]:::store
        VDB[("vector_db<br/>Chroma collection<br/>fomo_docs")]:::store
        DOCS[("docs.jsonl<br/>cleaned documents")]:::store
    end

    subgraph GCP ["External services: Google Cloud"]
        GEM["Gemini 3.8 Flash<br/>on Vertex AI"]:::external
        GCS[("GCS bucket<br/>copies for Cloud Run:<br/>published data,<br/>index archives")]:::external
    end

    U -- "loads the page" --> FE
    U -- "POST /ask" --> WF
    WF --> RET
    WF -- "plan and answer prompts" --> GEM
    WF -- "guarded read-only SQL" --> DB
    RET -- "POST /retrieve" --> RAG
    RAG -- "vector search" --> VDB
    RET -. "keyword search:<br/>hybrid and corpus" .-> DOCS
    GH -- "repositories, texts" --> CORPUS
    HN -- "stories" --> CORPUS
    CORPUS -- "exports" --> DB
    CORPUS -- "publishes" --> DOCS
    CORPUS -- "docs.jsonl" --> IDX
    IDX -- "writes" --> VDB
    FILES -.-> GCS
```

While it answers, the agent never calls GitHub or Hacker News: it reads what the batch half prepared. The design
document has the rest: the [solution architecture](../docs/design.md#3-solution-architecture) with the
[three ways the stack runs](../docs/design.md#three-run-modes), the
[technical architecture](../docs/design.md#4-technical-architecture) with the
[Cloud Run deployment view](../docs/design.md#cloud-run-deployment-view), the [data flow](../docs/design.md#5-data-flow),
two [sequence diagrams](../docs/design.md#6-sequence-diagrams) and the [API contract](../docs/design.md#7-api-contract).

**Design patterns.** The code uses these standard patterns:
- **Strategy and factory** for the retriever and the model client: the `Retriever` protocol and `get_retriever()`
  in `src/agent/agent/retrieval.py`, and `get_llm()` in `src/agent/agent/llm.py`, chosen by `FOMO_RETRIEVER` and
  `FOMO_LLM`.
- **Composite with graceful degradation**: `HybridRetriever` answers from one retriever when the other fails.
- **Adapter**: `HttpRetriever` connects the agent to the retrieval service.
- **Data transfer objects**: the Pydantic models in `contracts.py` are the contract between components.
- **Pipeline** of stages, in the corpus (`stages.py`) and in the agent workflow (`workflow.py`).
- **Guard**: a two-layer check on the model's SQL (`sqlguard.py`).
- **Retry** of failed model calls and failed SQL.
- **Circuit breaker** for benchmark runs (`circuit.py`).
- **Fake objects** (`fake_llm.py`, `fakes.py`) for the tests and the credential-free demo.

### One-command local demo

The demo needs only Docker: no `.env`, no GitHub token, no Gemini or Google Cloud credentials.

Bash (Linux, macOS, Git Bash on Windows):

```bash
./scripts/run_all.sh --demo
```

Windows PowerShell:

```powershell
.\scripts\run_all.ps1 -Demo
```

| Address | What is there |
|---|---|
| http://localhost:3000 | the React page |
| http://localhost:8000/docs | FastAPI's Swagger UI for the agent API: `POST /ask`, `GET /health`, `DELETE /sessions/{id}` |

- **What runs.** `agent-api` and `frontend` from [`docker-compose.demo.yml`](../docker-compose.demo.yml), the same
  stack that CI starts for the browser tests.
- **Data.** A synthetic DuckDB metrics database (7 repositories, 197 days ending 2026-10-14), built inside the
  container at every start, so the numbers are the same on every machine.
- **Model and retrieval.** The offline fake LLM and a demo retriever over 10 sample chunks packaged with the
  agent. Gemini and vector search take no part.
- **What to try.** The four example questions under the question box show an answer with its SQL and result
  table, a clarifying question (reply "GitHub stars" and it answers), an answer from a sample document with its
  source, and a refusal. Each one is a real `POST /ask` from the browser to the API.

<p align="center"><img src="../docs/ms4_evidence/demo_api.png" alt="Local demo with the fake LLM and synthetic data: Swagger UI, POST /ask returns HTTP 200 and an AgentResponse" width="640"><br>
<b>Local Demo — Fake LLM / Synthetic Data.</b> Swagger UI at <code>localhost:8000/docs</code>: <code>POST /ask</code> with
"What is uv?" returns HTTP 200 and the <code>AgentResponse</code> JSON (2026-11-30, 20:43 US Eastern)</p>

Stop the demo with `./scripts/run_all.sh --demo-down` (PowerShell: `.\scripts\run_all.ps1 -DemoDown`). The default
stack with real data, sample mode, ports and clean-up are described in [Run it](#run-it-one-command) and
[Demo mode](#demo-mode-one-command-no-credentials).

### CI and automated testing

<p align="center"><img src="../docs/ms4_evidence/ci_success.png" alt="GitHub Actions run #90 on commit 2b82228: all nine jobs passed" width="760"><br>
<b>GitHub Actions, workflow <code>tests</code>, run #90 on commit <code>2b82228</code> (push to <code>milestone4</code>): 9 of 9 jobs passed in 2 min 29 s</b></p>

The image is the left half of the run's page. The right half, which is empty apart from the search box and the
page's buttons, is cut; the full screenshot is
[`original/ci_success.png`](../docs/ms4_evidence/original/ci_success.png).

| Component | Tests | Line coverage |
|---|---:|---:|
| Agent / API ([`src/agent`](../src/agent/tests/)) | 311 | 95.73% |
| RAG ([`src/rag`](../src/rag/tests/)) | 74 | 96.18% |
| Corpus ([`src/corpus`](../src/corpus/tests/)) | 57 | 95.15% |
| Training ([`src/training`](../src/training/tests/)) | 57 | 93.11% |
| Frontend, Vitest ([`src/frontend/src/test`](../src/frontend/src/test/)) | 21 | not measured |
| Browser end to end, Playwright ([`app.spec.js`](../src/frontend/e2e/app.spec.js)) | 6 | n/a |
| Retrieval end to end ([`scripts/e2e_local.sh`](../scripts/e2e_local.sh)) | 5 checks | n/a |

The screenshot and the table are two different kinds of evidence:

- **GitHub Actions (the screenshot).** Every job of run #90 passed on GitHub's Linux runners: lint, the four
  Python suites, the image builds, the frontend tests and both end-to-end jobs. A Python suite passes only when
  its line coverage is at least 50%.
- **Local measurement (the table).** The four Python rows were measured on Windows with the commands CI runs:
  `rag` and `corpus` on 2026-11-30 at the same commit, `agent` and `training` on 2026-12-03 at commit `a71f51c` (Python 3.12 for `agent` and `training`, 3.14 for `rag` and `corpus`). CI
  writes its own coverage table to each job summary; those figures are not copied here. The last three rows count
  the tests in the linked files, which ran in the `frontend`, `e2e` and `e2e-retrieval` jobs of run #90.

How the workflow ([`.github/workflows/test.yml`](../.github/workflows/test.yml)) works:

- It has existed since Milestone 2, with a test job and a check of the Compose definition. Milestone 4 added
  lint, the coverage gate, the image builds, the frontend job and the two end-to-end jobs.
- It runs on every pull request and on every push to `main` and the milestone branches.
- It has six jobs that do not depend on each other. `test` is a matrix over `corpus`, `rag`, `agent` and
  `training`, which gives the nine job runs of the screenshot. A failure in one component does not hide the
  result of another.
- Each Python suite fails under 50% line coverage (`--cov-fail-under=50`; raised to 70% in Milestone 5).
- `compose` validates the Docker Compose definition and builds every image.
- `frontend` runs ESLint, the Vitest tests and the production build. `e2e` starts the demo stack and runs the
  Playwright tests in Chromium. `e2e-retrieval` runs `scripts/e2e_local.sh` on the default stack.
- **It does not deploy.** The workflow has no deployment step and uses no secrets; deployment to Cloud Run is
  started by hand. Continuous deployment is not implemented.
- **It has no path filters.** Every job runs on every change, including a change to documentation only. Why a
  simple filter by folder would not be safe is explained in
  [`docs/design.md`](../docs/design.md#continuous-integration).

Test levels, tools and the commands to run each suite yourself are in [Tests](#tests).

### Milestone 4 deliverables, item by item

| Deliverable | Where it is |
|---|---|
| 1. Complete application design document | [`docs/design.md`](../docs/design.md): 11 sections and 9 figures, written from the code on the `milestone4` branch; [code organization](../docs/design.md#8-code-organization) |
| 2. Solution architecture | [`design.md` section 3](../docs/design.md#3-solution-architecture): Figure 5 (also [above](#application-architecture-milestone-4)); process, execution and state; what each component is responsible for; the three ways the stack runs |
| 3. Technical architecture | [`design.md` section 4](../docs/design.md#4-technical-architecture): technology choices and the reason for each, the Google Cloud components in use, Figure 6 (the Cloud Run deployment view), the contracts between components |
| 4. Data flow | [`design.md` section 5](../docs/design.md#5-data-flow): Figure 7 (sources, ingestion, preprocessing, storage, index, online inference), the stages with their code, how each store is written and queried |
| 5. Sequence diagrams | [`design.md` section 6](../docs/design.md#6-sequence-diagrams): Figure 8 (one question from the page to the answer, with the error paths) and Figure 9 (clarification and a new chat) |
| 6. API contract | [`design.md` section 7](../docs/design.md#7-api-contract): endpoints, request and response fields, error behaviour and examples for the agent API and the retrieval API; the models in [`contracts.py`](../src/agent/agent/contracts.py) and [`rag/api.py`](../src/rag/rag/api.py); the live schema at `/docs` ([screenshot](../docs/ms4_evidence/demo_api.png)) |
| 7. UI mock-ups and user flow | [`design.md` section 2](../docs/design.md#2-ui-design-and-user-flows): three mock-ups ([`frontend1.png`](../slides_n_screenshots/frontend/frontend1.png), [`frontend2.png`](../slides_n_screenshots/frontend/frontend2.png), [`frontend3.png`](../slides_n_screenshots/frontend/frontend3.png); as one page in [`mockup.html`](../slides_n_screenshots/mockup.html)), the running page, the page layout, five user flows, the page states, and what is not built |
| 8. Frontend and backend integration | the React page ([`api.js`](../src/frontend/src/api.js)) calls `POST /ask` on the FastAPI service ([`api.py`](../src/agent/agent/api.py)); six browser tests drive the page against the running containers ([`app.spec.js`](../src/frontend/e2e/app.spec.js), CI job `e2e`); screenshots in [The working web application](#the-working-web-application) |
| 9. Retrieval integration | `rag-api` is in the default stack and `agent-api` waits for it ([`docker-compose.yml`](../docker-compose.yml)); the agent's retrievers, including hybrid, are in [`retrieval.py`](../src/agent/agent/retrieval.py); tested by [`test_agent_contract.py`](../src/rag/tests/test_agent_contract.py), [`test_hybrid.py`](../src/agent/tests/test_hybrid.py) and [`scripts/e2e_local.sh`](../scripts/e2e_local.sh) (CI job `e2e-retrieval`); measured in [`retrieval_ms4.md`](../benchmark/evaluation/retrieval_ms4.md): on 131 questions, Hit@5 is 0.176 with keyword search and 0.672 with hybrid retrieval; screenshots from Cloud Run: [the retrieval service answering `curl`](../docs/ms4_evidence/rag_cloudrun_curl.png) (with an earlier index of 7,981 chunks) and [the web app answering from release notes](../docs/ms4_evidence/app_hybrid_answer.png) (2026-11-21) |
| 10. One-command start | [`scripts/run_all.sh`](../scripts/run_all.sh) and [`scripts/run_all.ps1`](../scripts/run_all.ps1): `--demo` / `-Demo`, sample mode and the full run ([Run it](#run-it-one-command)); both scripts are tested against a stand-in `docker` in [`test_demo.py`](../src/agent/tests/test_demo.py) and [`test_startup.py`](../src/agent/tests/test_startup.py) |
| 11. Docker Compose configuration | [`docker-compose.yml`](../docker-compose.yml) (the default stack, with health checks), [`docker-compose.demo.yml`](../docker-compose.demo.yml) (the demo), one `Dockerfile` per service under `src/`; CI job `compose` validates the definition and builds every image ([`design.md`, Docker configuration](../docs/design.md#docker-configuration)) |
| 12. CI workflow | [`.github/workflows/test.yml`](../.github/workflows/test.yml): six jobs, nine job runs; run #90 on `2b82228` passed ([screenshot](../docs/ms4_evidence/ci_success.png)) |
| 13. Unit tests | for example the SQL guard and result matching ([`test_agent.py`](../src/agent/tests/test_agent.py)), rank fusion ([`test_hybrid.py`](../src/agent/tests/test_hybrid.py)), the content filter ([`test_content_filter.py`](../src/agent/tests/test_content_filter.py)), chunking ([`test_chunker.py`](../src/rag/tests/test_chunker.py)), each React component ([`components.test.jsx`](../src/frontend/src/test/components.test.jsx)) |
| 14. Integration tests | the agent workflow with a scripted model and a real DuckDB file ([`test_workflow.py`](../src/agent/tests/test_workflow.py)); both HTTP APIs through FastAPI's test client ([agent](../src/agent/tests/test_api.py), [rag](../src/rag/tests/test_api.py)); the corpus pipeline against a fake GitHub and Hacker News ([`test_corpus.py`](../src/corpus/tests/test_corpus.py)); the agent's retrievers against the retrieval service ([`test_agent_contract.py`](../src/rag/tests/test_agent_contract.py)); the page with a faked network ([`App.test.jsx`](../src/frontend/src/test/App.test.jsx)) |
| 15. Browser and system end-to-end tests | six Playwright tests against the running demo stack ([`app.spec.js`](../src/frontend/e2e/app.spec.js)) and five checks of the default stack with the retrieval service ([`scripts/e2e_local.sh`](../scripts/e2e_local.sh)); both run in CI |
| 16. Backend test coverage above 50% | 95.73% for the API and backend (`src/agent`), 93.11% to 96.18% for the other Python suites, measured locally ([table](#ci-and-automated-testing)); CI fails a suite under 50% |
| 17. README and reproducibility instructions | this section; [Run it](#run-it-one-command) and [Demo mode](#demo-mode-one-command-no-credentials) for start-up; [Tests](#tests) for the commands of every suite; [`design.md` section 9](../docs/design.md#9-local-startup-and-deployment-readiness) for local start-up and deployment readiness |

### Milestone 4 known limitations

1. **The credential-free demo is a simulation.** It uses a fake LLM, a demo retriever over sample chunks and a
   synthetic database. It shows that the parts work together and says nothing about answer quality. The
   automated tests use the same kind of fakes, so a green CI run is no evidence of Gemini access either.
2. **Gemini access has been inconsistent.** Google restricted Gemini access for the team's cloud project on
   2026-11-06 and again on 2026-11-21, and for a second project during a pipeline run on 2026-11-11
   ([Run 1](#run-1-2026-11-11-project-fomo-ivy)). During a restriction every model call returns `403`, and the
   app replies to each question with an error.
3. **The deployed app was refused again on 2026-11-30.** Access was reported restored on 2026-11-24, but a manual
   test of the deployed Cloud Run app on 2026-11-30 returned `403 PERMISSION_DENIED` with Google's terms-of-use
   policy message. This README does not claim that the deployed app can answer today.
4. **The cause is not confirmed.** Google has not said what triggered the restrictions. The content filter keeps
   some scraped text out of the prompts, but nothing shows that this text was the cause, and the filter does not
   guarantee that access stays open.
5. **The evaluation circuit breaker limits the damage; it does not prevent it.** It stops a benchmark run at the
   first `403`, so a restricted project is not sent the rest of the questions
   ([Evaluation safety](#evaluation-safety-a-refused-model-stops-the-run)). It does not prevent the restriction
   itself, and it does not cover the production `POST /ask` route, which also has no authentication and no rate
   limit.
6. **Continuous deployment is future work.** Deployment to Cloud Run is started by hand with scripts. CI tests and
   builds and does not deploy.

The full list, written on 2026-11-24 and so before the test of 2026-11-30, is in
[`docs/design.md`](../docs/design.md#known-limitations), with the planned next steps under
[Future work](../docs/design.md#future-work).

## What changed since Milestone 2

Milestone 3 adds training, serverless deployment, an automated ML pipeline and production monitoring on top of the
Milestone 2 system. Everything from Milestone 2 still works as before; the sections it documents are kept below.

- **Fine-tuning with experiment tracking (new component).** [`src/training/`](../src/training/README.md) fine-tunes
  Gemini on Vertex AI for the agent's answer step, using LoRA supervised tuning of `gemini-3.5-flash`. Every tuning
  run and every evaluation is logged to one Weights & Biases project, so the tuned model can be compared with the
  base model and with the model in production. See
  [Fine-tuning and experiment tracking](#fine-tuning-and-experiment-tracking-milestone-3).
- **Vertex AI pipeline (new).** [`src/training/training/pipeline.py`](../src/training/training/pipeline.py) chains
  building the tuning data, running the tuning job and evaluating the tuned model as one Kubeflow pipeline on
  Vertex AI, and [`scripts/run_pipeline.sh`](../scripts/run_pipeline.sh) sets it up, builds its image and submits it.
- **Serverless deployment (new).** `agent-api` and the `frontend` can run on Cloud Run as two public services,
  deployed and redeployed with [`scripts/deploy_cloudrun.sh`](../scripts/deploy_cloudrun.sh). Because Cloud Run has no
  data folder, the agent now downloads the newest published data version from the team bucket when it starts
  ([`src/agent/agent/fetch_data.py`](../src/agent/agent/fetch_data.py)). See
  [Deploy to Cloud Run](#deploy-to-cloud-run-milestone-3).
- **Monitoring (new).** Monitoring is organized in three layers: data quality (the corpus checks and the data
  version behind every answer), model performance (benchmark scores per model in W&B, with the limits of the LLM
  judge stated), and system health (one structured Cloud Logging entry per question with behaviour, latency per
  step and errors, [`src/agent/agent/logs.py`](../src/agent/agent/logs.py), and logs-based metrics and alert policies
  on them kept as code in [`config/monitoring/`](../config/monitoring/)). See [Monitoring](#monitoring).
- **Agent changes.** The answer step can use a separate model (`LLM_ANSWER_MODEL`, for example the tuned endpoint)
  while planning and SQL stay on `gemini-3.8-flash`. `agent evaluate` can now score one split of the benchmark
  (`--split test`) and log the scores to W&B (`--wandb`, [`src/agent/agent/tracking.py`](../src/agent/agent/tracking.py)).
  New tests cover the deployment path and the tracking ([`test_serving.py`](../src/agent/tests/test_serving.py),
  [`test_tracking.py`](../src/agent/tests/test_tracking.py)).
- **Evaluation design.** An audit of the test questions' answer key ([`benchmark/audit/`](../benchmark/audit/README.md)),
  a lenient behaviour score for clarify items, and a paired comparison of answer models with confidence intervals
  ([`benchmark/evaluation/`](../benchmark/evaluation/README.md)). See
  [Milestone 3 runs: evidence and results](#milestone-3-runs-evidence-and-results).
- **Benchmark.** A 500-question set written from the frozen data version `fa1124059b1db141`
  ([`benchmark/questions/questions_ms3.json`](../benchmark/questions/questions_ms3.json)) was added,
  with the results of its evidence queries in [`benchmark/query_results/`](../benchmark/query_results/). A fixed
  train / validation / test split ([`benchmark/splits/split_v1.json`](../benchmark/splits/split_v1.json)) keeps the
  questions we tune on apart from the questions we report scores on. A second set of 150 multi-turn
  conversations ([`benchmark/questions/questions_ms3_multiturn.json`](../benchmark/questions/questions_ms3_multiturn.json))
  grades follow-up questions, and the tuning data now holds both single-turn and follow-up examples
  ([src/training/README.md](../src/training/README.md#tuning-files-trainingbuild_sftpy)). The LLM judge gives half
  credit for a rubric point made in part and reports a pass rate.
- **Content filter.** Text that is sexual, about jailbreaks or uncensored models, or reads like a prompt injection
  is withheld from every prompt ([`src/agent/agent/content_filter.py`](../src/agent/agent/content_filter.py)), so
  scraped READMEs cannot get the project's Gemini access suspended again.
- **Docker Compose.** A `training` service runs the fine-tuning commands locally, and the credentials override
  ([`docker-compose.adc.example.yml`](../docker-compose.adc.example.yml)) now also mounts your Google login into it.
- **Retrieval service (new).** The vector store in [`src/rag`](../src/rag/README.md#retrieval-service-milestone-3) can
  now run as its own HTTP service (`rag serve`: `POST /retrieve`, `GET /health`), which is what the agent's
  `FOMO_RETRIEVER=http` setting calls. `retrieve()` returns the document behind every chunk (title, link, repository)
  and can filter by document type, repository and area. The service writes one structured log entry per request, and
  [`scripts/deploy_rag.sh`](../scripts/deploy_rag.sh) publishes the index and deploys it to Cloud Run as `fomo-rag-api`.
  The rag suite went from 3 to 44 offline tests, including contract tests against the agent's own retrievers.
  Since Milestone 4 it is deployed on Cloud Run (<https://fomo-rag-api-ob5msenqia-ue.a.run.app>) and the deployed
  agent uses it: `FOMO_RETRIEVER=hybrid` merges its results with keyword search and falls back to keyword search
  if the service fails. Its index (139,307 chunks: every README and HN story, each repository's 10 newest release
  notes) is built by a Cloud Run job. On the 131 benchmark questions that name their evidence documents, a right
  document is in the top 5 for 67% of questions, up from 18% with keyword search alone; end to end on the 85 test
  questions, behaviour accuracy went from 0.494 to 0.565 while answer coverage stayed about the same (0.306 to
  0.337). Method, numbers and limits: [`benchmark/evaluation/retrieval_ms4.md`](../benchmark/evaluation/retrieval_ms4.md);
  the web app answering from retrieved release notes: [`docs/ms4_evidence/app_hybrid_answer.png`](../docs/ms4_evidence/app_hybrid_answer.png).

## Run it (one command)

The same code runs in three ways. The first two start with one command on your machine; the third is the Cloud Run
deployment of Milestones 3 and 4. The Milestone 5 deployment, on Kubernetes, is in [`docs/deployment.md`](../docs/deployment.md).

| | Credential-free demo | Default local stack | Cloud Run deployment |
|---|---|---|---|
| Start | `./scripts/run_all.sh --demo` | `./scripts/run_all.sh` (`SAMPLE=1` for a 2-area sample) | [`scripts/deploy_cloudrun.sh`](../scripts/deploy_cloudrun.sh) and [`scripts/deploy_rag.sh`](../scripts/deploy_rag.sh), by hand |
| Services | `agent-api`, `frontend` | `rag-api`, `agent-api`, `frontend`, after the corpus stages and `rag index` | `fomo-frontend`, `fomo-agent-api`, `fomo-rag-api` |
| Model | offline fake LLM (no Gemini) | Gemini; the fake LLM when neither `GCP_PROJECT` nor `GEMINI_API_KEY` is set | Gemini on Vertex AI |
| Retrieval | sample chunks packaged with the agent (`FOMO_RETRIEVER=fake`) | vector search through `rag-api` (`http`) | keyword search plus vector search (`hybrid`), once `fomo-rag-api` is connected |
| Data | synthetic, built inside the container | collected by the corpus into `data/` (into `data/sample/` with `SAMPLE=1`) | the newest published version, downloaded from the bucket |
| Needs | Docker | Docker and a GitHub token | a GCP project and `gcloud` |
| Details | [Demo mode](#demo-mode-one-command-no-credentials) | this section | [Deploy to Cloud Run](#deploy-to-cloud-run-milestone-3) |

**Try the app, no configuration** (Docker with Compose v2 only; no credentials, no data to prepare):

```bash
./scripts/run_all.sh --demo          # Windows PowerShell: .\scripts\run_all.ps1 -Demo
```

Then open the frontend at http://localhost:3000; the API is at http://localhost:8000 (`GET /health`, `POST /ask`,
schemas at http://localhost:8000/docs). This demo stack ([`docker-compose.demo.yml`](../docker-compose.demo.yml)) runs
`agent-api` with the offline fake LLM over a synthetic metrics database it builds at startup and sample documents,
so answers are prefixed `[fake LLM]`. `./scripts/run_all.sh --demo-down` stops it; details in
[Demo mode](#demo-mode-one-command-no-credentials) below.

**The default local stack** (real data) needs Docker with Compose v2 and a GitHub token. Google credentials are
optional: when neither `GCP_PROJECT` nor `GEMINI_API_KEY` is set, the agent uses its offline fake LLM, so the whole
stack still comes up.

```bash
git clone <this repository> FOMOsavior && cd FOMOsavior
cp .env.example .env            # put GITHUB_TOKEN in it (git-ignored)
SAMPLE=1 ./scripts/run_all.sh   # ~2 min on a 2-area sample, then the web app on http://localhost:3000
./scripts/run_all.sh            # the real thing: every area in config/areas.yaml (first corpus pass 1-2 h)
```

**Sample mode.** `SAMPLE=1` (Windows PowerShell: `.\scripts\run_all.ps1 -Sample`) keeps everything it writes under
`data/sample/`, and the stack it starts answers from that sample: `agent-api` is given `data/sample/fomo.duckdb`,
the metrics database the sample run exports. A full run's `data/fomo.duckdb` is neither read nor changed.
`./scripts/run_all.sh --serve` serves the full data again; `SAMPLE=1 ./scripts/run_all.sh --serve` serves the
sample without collecting again.

`run_all.sh` (Windows: `.\scripts\run_all.ps1`) builds every image and runs, each step in its own container:
corpus `select → ingest → process → publish → verify` (publish also exports `data/fomo.duckdb`, the metrics
database the agent queries), then `rag index`, then a dated data snapshot, then `rag-api` + `agent-api` + `frontend`
stay up. The script then waits until `agent-api` answers and reports that its metrics database exists
(`GET /health`, `db_exists`). If the database is missing, it names the file and stops with an error instead of
printing `running.`
The agent retrieves through `rag-api` (`FOMO_RETRIEVER=http`), which serves the vector store `rag index`
built from the same `docs.jsonl`; `FOMO_RETRIEVER=corpus` switches back to keyword search.
`docker compose --profile pipeline up` is the same chain as compose dependencies; `docker compose down` stops
everything. Run any piece alone with `docker compose run --rm <service> <command>`; each service README lists its
commands.

### Demo mode: one command, no credentials

Needs only Docker: Docker Desktop, or Docker Engine with a current Compose v2 (the script uses
`up --wait --wait-timeout`). No GitHub token, no Google login, no `.env`.

```bash
./scripts/run_all.sh --demo          # Windows PowerShell: .\scripts\run_all.ps1 -Demo
```

The script builds the `agent-api` and `frontend` images and starts [`docker-compose.demo.yml`](../docker-compose.demo.yml),
the same stack CI starts for the end-to-end tests. By hand, without the script:
`docker compose -f docker-compose.demo.yml up --build` (CI: `up -d --build --wait`).

- The demo is a Compose project of its own, `fomo-demo`, separate from `docker-compose.yml`: it mounts neither
  `data/` nor `secrets/`, passes no credentials into its containers, and leaves a normal stack's containers alone.
- At every start `agent-api` builds a synthetic metrics database with `agent fake-db` inside its container
  (`/tmp/demo.duckdb`). Its dates are fixed, so the numbers are the same on every machine and every day.
- `agent-api` is healthy once `GET /health` reports `db_exists: true`, and the frontend starts after that. The script
  prints the URLs only after that check, and the web app, answer from your machine:

| | URL |
|---|---|
| Web app | http://localhost:3000 |
| API (interactive docs) | http://localhost:8000/docs |
| Health | http://localhost:8000/health (`db_exists: true` when ready) |

In the web app, the example questions under the question box show the main behaviours:
- an answer with its SQL and a result table;
- a clarifying question (reply "GitHub stars" and it answers);
- an answer from the sample documents, with its source;
- a refusal.

Every answer is a real `POST /ask` from the browser to the API.

Stop and clean up:

```bash
./scripts/run_all.sh --demo-down     # Windows PowerShell: .\scripts\run_all.ps1 -DemoDown
```

This is `docker compose -f docker-compose.demo.yml down`: it removes the demo's containers and network, and the
synthetic database goes with `agent-api`'s container; the demo writes nothing on your machine. The images stay for a
quicker next start. To remove them too: `docker compose -f docker-compose.demo.yml down --rmi local`.

| | Demo mode (`--demo`) | Real Gemini mode (the pipeline above, with Google credentials) |
|---|---|---|
| Data | synthetic: 7 repos, 197 days ending 2026-10-14, built inside `agent-api`'s container at every start; the same metrics every time (only the time stamps of when it was built differ) | collected by the corpus from GitHub and Hacker News (`data/fomo.duckdb`) |
| Answers | offline fake LLM: keyword rules pick the behaviour and SQL questions all run one fixed query; answers start with `[fake LLM]` | Gemini (`gemini-3.8-flash`) plans the SQL and writes the answer |
| Retrieval | sample chunks packaged with the agent (`FOMO_RETRIEVER=fake`) | the retrieval service `rag-api` over the vector store (`FOMO_RETRIEVER=http`); the Cloud Run deployment also merges in keyword search (`hybrid`) |
| Credentials | none: the demo's containers get no credentials, whatever `.env` holds | GitHub token, and Google ADC or `GEMINI_API_KEY` |
| Network | to build the images (base images, Python and npm packages); the API docs page (`/docs`) loads Swagger UI from a CDN in your browser | GitHub, Hacker News, Vertex AI |
| Shows | the app working end to end: web page, API, SQL guard, conversation memory, answer / clarify / refuse | real answers about real projects |

- **Ports:** if 8000 or 3000 is taken (for example by a running normal stack), set `AGENT_API_PORT` and
  `FRONTEND_PORT` in `.env`; the demo builds the web app against the API port it uses. The browser tests then need
  `E2E_BASE_URL` and `E2E_API_URL` ([Tests](#tests)).
- **Platforms:** the Bash script (Linux, macOS, Git Bash on Windows) uses `curl` for its final check, and the
  PowerShell one uses `Invoke-RestMethod`; both start the same Compose file as CI.
- **Tests:** [`src/agent/tests/test_demo.py`](../src/agent/tests/test_demo.py) checks, with no Docker needed, the demo
  stack's definition, its database (fixed dates, the same metrics every time, never the real snapshot), the example
  questions through `POST /ask`, the health check, and both scripts against a stand-in `docker`. The browser tests in
  [`src/frontend/e2e/`](../src/frontend/e2e/app.spec.js) run against the real demo stack ([Tests](#tests)).

## What is inside

Layout follows the course [project-setup-template](https://github.com/dlops-io/project-setup-template/tree/milestone2):
one folder per service under `src/`, each with `Dockerfile`, uv `pyproject.toml` + `uv.lock`, `README.md`, `tests/`;
one root `docker-compose.yml`. No PostgreSQL / Chroma server containers: the data layer is DuckDB files and Chroma's
embedded mode under `data/`.

| Template role | Service | Contributor | Does | In → out |
|---|---|---|---|---|
| data-collector + data-processor | [`src/corpus`](../src/corpus/README.md) | Kaijie | daily: the hot projects of every area (stars gained in 30 d), their README / release notes / HN threads; clean, contract, metrics + drift, data version; exports the metrics database | `config/areas.yaml` → `data/docs.jsonl`, `hot.json`, daily ledger, `fomo.duckdb` |
| data-processor | [`src/rag`](../src/rag/README.md) | Monica | chunk, embed (MiniLM), Chroma store, retrieve | `docs.jsonl` → `data/vector_db`; query → chunks |
| api-service | [`src/agent`](../src/agent/README.md) | Nick, Zun (LLM) | retrieve → plan (Gemini 3.8 Flash) → SQL guard → answer → memory | `POST /ask` → `AgentResponse` |
| frontend-app | [`src/frontend`](../src/frontend/README.md) | Ivy | one page: question, answer / clarify / refuse cards, evidence panel | user → `POST /ask` |
| – | [`benchmark/`](../benchmark/README.md) | whole team | question sets (gold SQL, reference answers, RAG evidence) + scorer | questions → `benchmark/results/` |

## Architecture

The current architecture, with the retrieval service between the agent and the vector store, is in
[`docs/design.md`](../docs/design.md#3-solution-architecture). The picture below is the pipeline as built in
Milestone 2: configuration in, containers in the middle, data and the web page out.

```mermaid
flowchart TB
    classDef cfg fill:#e5e7eb,stroke:#6b7280,color:#111827
    classDef svc fill:#dbeafe,stroke:#2563eb,color:#111827
    classDef data fill:#fde68a,stroke:#d97706,color:#111827
    classDef llm fill:#ede9fe,stroke:#7c3aed,color:#111827
    classDef ui fill:#d1fae5,stroke:#059669,color:#111827
    classDef box fill:#f8fafc,stroke:#94a3b8,color:#334155

    AY[areas.yaml]:::cfg --> CORPUS
    subgraph CORPUS ["corpus: once a day"]
        direction LR
        CP[select]:::svc --> IN[ingest]:::svc --> PR[process]:::svc --> PB[publish]:::svc --> VF[verify]:::svc
    end
    CORPUS --> DOCS[("docs.jsonl: texts<br/>hot.json: top projects per area")]:::data
    CORPUS --> DB[("fomo.duckdb<br/>metrics views")]:::data
    DOCS --> RI[rag index]:::svc --> VDB[("vector_db")]:::data
    subgraph API ["agent-api"]
        direction LR
        RT[retrieve]:::svc --> PL[plan]:::llm --> G[SQL guard]:::svc --> AN[answer]:::llm
    end
    DOCS -- "agent sends keyword search ↑<br/>matching texts come back ↓" --> API
    VDB -. "agent sends vector query ↑<br/>top-k chunks come back ↓" .-> API
    DB -- "agent sends SQL ↑<br/>rows come back ↓ (stars, releases, HN)" --> API
    UI[frontend]:::ui <-- "POST /ask → · ← AgentResponse" --> API
    DB --> EV[evaluate]:::svc --> RS[("results")]:::data
    class CORPUS,API box
```

Grey = config files, blue = containers, yellow = data under `data/`, purple = Gemini calls, green = the web page. The agent has two inputs from the same corpus: **text** (docs.jsonl, via retrieval) for "what is X", and **numbers** (fomo.duckdb, via SQL it writes itself) for "what is hot / how many stars / releases / since when"; the hot ranking comes from `repo_trends` there, which also covers the seed projects `hot.json` leaves unranked.

## Data versioning

| Data | Versioned how | Read by |
|---|---|---|
| corpus documents | daily ledger `data/docs/<day>.jsonl.gz` (append-only, dated) + `data_version` = sha256 of all current (doc_id, content_hash), stamped in every published file; `CORPUS_DVC=1` pins each cycle with DVC + git tag | rag-index, agent |
| `fomo.duckdb` (metrics), `hot.json`, manifest, `vector_db` | `fomo.duckdb` is rebuilt by the corpus at every publish and records the `data_version` it came from (`export_meta`); `scripts/snapshot.sh` → `data/snapshots/<UTC time>/` with `VERSION.json` (sha256 per file, corpus `data_version`, git commit, which container reads what); taken at the end of every `run_all.sh`; `--list` shows them | agent-api (SQL), rag (query) |
| benchmark sets | git (`version`, `snapshot_date` in the file) | agent evaluate |

**On GCP.** Everything lands in one bucket, `gs://fomosavior-dvc-508704` (us-east1, same region as the VM, public
access blocked; the VM's service account writes to it, no key file):

| Prefix | What | Written by |
|---|---|---|
| `dvc/` | DVC remote: the corpus's daily ledger, `hot.json` and manifest, content-addressed | the corpus daemon on the VM, every 24 h (`CORPUS_DVC=1`): `dvc add` → `dvc push` → git commit + tag `corpus_<data_version>` |
| `serving/<data_version>/` + `serving/latest.json` | what the serving containers read: `docs.jsonl.gz`, `hot.json`, `fomo.duckdb`, manifest, DVC pointers; one immutable folder per version, `latest.json` points at the newest | `scripts/bucket_sync.sh push` on fomo-ms2, hourly cron (no-op unless the corpus published a new version) |
| `rag/` | dated tarballs of the Chroma vector store (`vector_db_<UTC time>.tar.gz`) | after a `rag index` run |
| `sample/<UTC time>/` | the complete sample pipeline run: `docs.jsonl`, `hot.json`, `fomo.duckdb`, manifest, logs | after `SAMPLE=1 ./scripts/run_all.sh` |
| `snapshots/` | `scripts/snapshot.sh` output (`VERSION.json` + hashed files) | after a full `run_all.sh` |

**Who reads it.** fomo-ms2 is the only producer. fomo-frontend runs `scripts/bucket_sync.sh pull <repo> --restart`
hourly from cron: when `latest.json` names a new version it downloads it into `data/` and restarts `agent-api`. A laptop
gets the same data with `./scripts/bucket_sync.sh pull` (after `gcloud auth login`), or any earlier one with
`--version <data_version>`; `./scripts/bucket_sync.sh list` shows what is there.

Any corpus version comes back with `git checkout corpus_<data_version> && dvc pull` in the VM's checkout (the
daemon's commits and tags stay on the VM unless `CORPUS_DVC_GIT_PUSH=1`). Set up on 2026-10-21: bucket,
`dvc init`, `dvc remote add -d gcs gs://fomosavior-dvc-508704/dvc`, `CORPUS_DVC=1` in the VM's `.env`.

## Evidence

corpus full sample run (log, input, outputs, metrics): [`src/corpus/examples/`](../src/corpus/examples/README.md) ·
rag retrieval example, indexing log, dated Chroma snapshot and Hit@3 benchmark: [`src/rag/retrieval_example.txt`](../src/rag/retrieval_example.txt),
[`src/rag/SNAPSHOT_BENCHMARK.md`](../src/rag/SNAPSHOT_BENCHMARK.md), [`src/rag/snapshots/`](../src/rag/snapshots/) ·
agent responses per behavior, latency per step, comparison with plain / search-grounded Gemini:
[`src/agent/examples/`](../src/agent/examples/), [`src/agent/evidence/`](../src/agent/evidence/README.md) ·
VM screenshots, wireframe and slides: [`slides_n_screenshots/`](../slides_n_screenshots/README.md).

## Milestone 2 deliverables, item by item

| Course deliverable | Where it is |
|---|---|
| 1. Virtual environment: screenshot of running instances | [`slides_n_screenshots/vm/`](../slides_n_screenshots/README.md): Compute Engine instance list (`01_instances.png`) and `docker ps` on the VM with every container up (`02_docker_ps.png`); VM setup steps in [GCP VM](#gcp-vm) |
| 2. Containerized pipeline: Dockerfiles + build instructions | one per service: [`src/corpus/Dockerfile`](../src/corpus/Dockerfile), [`src/rag/Dockerfile`](../src/rag/Dockerfile), [`src/agent/Dockerfile`](../src/agent/Dockerfile), [`src/frontend/Dockerfile`](../src/frontend/Dockerfile); `docker compose build` builds all |
| 2. `pyproject.toml` with uv per container | [`src/corpus/pyproject.toml`](../src/corpus/pyproject.toml), [`src/rag/pyproject.toml`](../src/rag/pyproject.toml), [`src/agent/pyproject.toml`](../src/agent/pyproject.toml) (+ `uv.lock` each); frontend uses `package.json` |
| 2. Scripts / `docker-compose.yml` | [`docker-compose.yml`](../docker-compose.yml) (includes [`src/corpus/docker-compose.yml`](../src/corpus/docker-compose.yml)), [`scripts/run_all.sh`](../scripts/run_all.sh), [`scripts/snapshot.sh`](../scripts/snapshot.sh), [`scripts/corpus_up.sh`](../scripts/corpus_up.sh) |
| 2. Pipeline documentation and exact run instructions | [Run it](#run-it-one-command) above; per service: [`src/corpus/README.md`](../src/corpus/README.md), [`src/rag/README.md`](../src/rag/README.md), [`src/agent/README.md`](../src/agent/README.md), [`src/frontend/README.md`](../src/frontend/README.md) |
| 2. Data / version tracking | [Data versioning](#data-versioning): daily ledger + `data_version`, `scripts/snapshot.sh` → `VERSION.json` per snapshot, `export_meta` in `fomo.duckdb`, [`src/rag/snapshots/`](../src/rag/snapshots/) for the Chroma index |
| 2. Evidence end-to-end: logs + sample input → output | [`src/corpus/examples/`](../src/corpus/examples/README.md): `areas.sample.yaml` in, `run.log`, `output/` (docs sample, hot.json, manifest, metrics, checks) out; `SAMPLE=1 ./scripts/run_all.sh` reproduces it |
| 3. RAG: containerized chunking, vectorization, DB integration | [`src/rag/`](../src/rag/README.md): `chunker.py`, `index.py` (embeddings), `store.py` (Chroma); services `rag` / `rag-index` in compose |
| 3. RAG: design and usage docs | [`src/rag/README.md`](../src/rag/README.md) |
| 3. RAG: logs of runs with sample data | [`src/rag/SNAPSHOT_BENCHMARK.md`](../src/rag/SNAPSHOT_BENCHMARK.md) (document and chunk counts, snapshot id), [`src/rag/snapshots/`](../src/rag/snapshots/) |
| 3. RAG: one end-to-end retrieval example | [`src/rag/retrieval_example.txt`](../src/rag/retrieval_example.txt) (query → 3 retrieved contexts), [`src/rag/evidence/query_vm.log`](../src/rag/evidence/query_vm.log) (the same run inside the `rag` container on the GCP VM); Hit@3 on [`benchmark/questions_monica_rag.json`](../benchmark/questions/questions_monica_rag.json) via `src/rag/scripts/evaluate_monica_rag.py` |
| 4. Vision / other modalities | not applicable (LLM team: item 3 instead) |
| 5. Application mock-up + minimal working skeleton | mock-up: [`slides_n_screenshots/frontend/mockup.html`](../slides_n_screenshots/frontend/mockup.html) (static page, same layout and CSS as the app, one sample response per behavior); the running page: [`slides_n_screenshots/frontend/`](../slides_n_screenshots/frontend/) (`frontend1-3.png`); skeleton: [`src/frontend/`](../src/frontend/README.md) (React page) talking to [`src/agent`](../src/agent/README.md) `POST /ask`; `docker compose up -d agent-api frontend` → http://localhost:3000 |
| Agent evidence (extra) | [`src/agent/examples/`](../src/agent/examples/) (one `AgentResponse` per behavior), [`src/agent/evidence/`](../src/agent/evidence/README.md) (latency per step, agent vs plain / search-grounded Gemini) |
| Benchmarks (extra) | [`benchmark/README.md`](../benchmark/README.md): gold SQL (`questions_ms2.json`, `questions_ms2_zun.json`), reference answers (`questions_ms2_kaijie.json`, `questions_ms2_ivy.json`), RAG evidence (`questions_monica_rag.json`) |

## Credentials

`.env` and `secrets/` are git-ignored. `GITHUB_TOKEN` (corpus) goes in `.env`. Gemini: either your own
gcloud login mounted read-only through `docker-compose.override.yml` (copy `docker-compose.adc.example.yml`), or
`GEMINI_API_KEY`, or `FOMO_LLM=fake` for offline work; on the GCP VM the VM's service account is used, no file at
all. Per-service details and the step-by-step login: [`docs/credentials.md`](../docs/credentials.md).

## GCP VM

```bash
# Compute Engine -> e2-medium, Debian 12, 30 GB; then on the VM:
curl -fsSL https://get.docker.com | sudo sh && sudo usermod -aG docker $USER && newgrp docker
git clone <this repository> FOMOsavior && cd FOMOsavior
cp .env.example .env && nano .env && SAMPLE=1 ./scripts/run_all.sh && ./scripts/corpus_up.sh   # 24 h daemon + dashboard
./scripts/run_all.sh --serve              # later, once the daemon has exported data/fomo.duckdb: serve it instead of the sample
docker compose ps                                                                               # screenshot -> slides_n_screenshots/vm/
gcloud compute ssh <vm> -- -L 3000:localhost:3000 -L 8000:localhost:8000 -L 8501:localhost:8501  # from your laptop
```

## Deploy to Cloud Run (Milestone 3)

`agent-api` and the `frontend` also run on Cloud Run as two public services; the corpus daemon stays on the
pipeline VM. Cloud Run has no `data/` mount, so at startup `agent serve` downloads the newest published version
(`fomo.duckdb`, `docs.jsonl.gz`, `hot.json`) from `gs://fomosavior-dvc-508704/serving/` (`FOMO_DATA_BUCKET`,
[`src/agent/agent/fetch_data.py`](../src/agent/agent/fetch_data.py)). It runs as its own service account through
Application Default Credentials (Vertex AI user, bucket reader): no key file anywhere.

**Milestone 4** adds a third service, `fomo-rag-api` (the retrieval service), and a Cloud Run job,
`fomo-rag-index`, that builds its index from the published corpus. Both are deployed with
[`scripts/deploy_rag.sh`](../scripts/deploy_rag.sh). The header of the script describes each step (`setup`,
`index-job`, `deploy`, `promote`, `connect`, `disconnect`), and
[`src/rag/README.md`](../src/rag/README.md#status-and-limits) records what is deployed. `connect` redeploys `agent-api`
with `FOMO_RETRIEVER=hybrid`: keyword search plus the retrieval service.
`deploy_cloudrun.sh deploy` keeps that setting for as long as `fomo-rag-api` exists. This is different from the
local stack, where the agent uses vector search only (`FOMO_RETRIEVER=http`). Every deployment is started by hand:
the CI workflow tests and builds, and does not deploy.

```bash
scripts/deploy_cloudrun.sh setup     # once: enable APIs, create the image repository and the service account
scripts/deploy_cloudrun.sh deploy    # build both images (Cloud Build, tagged with the git commit) and deploy;
                                     # run it again to redeploy after a code change
scripts/deploy_cloudrun.sh refresh   # new agent-api revision, which downloads the newest data version
scripts/deploy_cloudrun.sh urls      # the two service URLs
```

Settings (in the script): region `us-east1`; agent-api 4 GiB (the keyword index alone takes about 1.2 GiB), 0 to 1 instances (conversation memory lives in the
process, and one instance caps Gemini cost; a cold start downloads the latest data); the frontend is built with the
agent-api URL baked in ([`src/frontend/cloudbuild.yaml`](../src/frontend/cloudbuild.yaml)), and agent-api only allows
that page's origin (`FOMO_CORS_ORIGINS`).

**API.** Endpoints ([`src/agent/agent/api.py`](../src/agent/agent/api.py); schemas at `<url>/docs`, sample responses in
[`src/agent/examples/`](../src/agent/examples/)):

| endpoint | input | output |
|---|---|---|
| `POST /ask` | `{"question": "...", "session_id": "optional, from the last response"}` | `AgentResponse`: `behavior` (answer / partial / clarify / refuse / error), `answer`, `definition`, `sql`, `table`, `sources`, `data_window`, `trace` (time per step) |
| `GET /health` | – | provider, model, retriever, database status |
| `DELETE /sessions/{id}` | – | forgets a conversation |

```bash
API=$(gcloud run services describe fomo-agent-api --region us-east1 --format 'value(status.url)')
curl -s "$API/health"
curl -s -X POST "$API/ask" -H 'Content-Type: application/json' \
  -d '{"question": "Which rl-embodied projects gained the most stars in the last 30 days?"}'
```

The deployed service answering that request, with curl (full response:
[`docs/ms3_evidence/curl_ask.json`](../docs/ms3_evidence/curl_ask.json)) and in the web app (`fomo-frontend`), which
shows the answer, the result table and how it was measured (definition, data window, latency and model):

<table>
<tr>
<td width="50%"><img src="../docs/ms3_evidence/curl_ask.png" alt="curl to the agent-api on Cloud Run"></td>
<td width="50%"><img src="../docs/ms3_evidence/app_answer.jpg" alt="the web app on Cloud Run"></td>
</tr>
<tr>
<td align="center">curl to the agent-api on Cloud Run</td>
<td align="center">the web app on Cloud Run</td>
</tr>
</table>

Tests: `src/agent/tests/test_api.py` (endpoints, sessions, error responses) and
[`test_serving.py`](../src/agent/tests/test_serving.py) (log entries, data download), offline with the fake LLM.

## Monitoring

Monitoring is organized in three layers: whether the data is right, whether the model still answers well, and
whether the service is up. A problem in one layer is usually invisible in the others (a perfectly healthy
service can serve answers built on broken data), so each layer has its own checks. For each layer, the list
below says what we check, where the result shows up, and what is not covered yet.

### 1. Data quality: is the data the agent answers from correct?

The agent answers only from the data the corpus daemon collects, so a broken collection run would make answers
wrong without raising any error.

- **Checks on every collection cycle** ([`src/corpus/corpus/checks.py`](../src/corpus/corpus/checks.py)). Before a
  cycle, `preflight` checks the configuration, the GitHub token and quota, disk space and the schema, and stops
  the cycle when one fails. After it, `postcheck` checks rules the data must satisfy: the ranking has hot
  projects, no document has two current versions or a date in the future, every document's hash matches its
  text, HTML has been cleaned out, and at least 90 % of tracked projects have a README. Results are stored in
  the `health_check` table, and `corpus status` prints the latest failures (`corpus check` reruns them).
- **Which data answered.** Every published version has a `data_version`. The agent logs the version it
  downloaded at startup (`event: fetch_data`) and the version behind every answer (`data_version` in each
  `ask` entry below), so a wrong answer can be traced to the data it came from.
- **Data used for training.** The tuning data is built from evidence query results on the frozen version
  `fa1124059b1db141`. Each result is checked against the hash the benchmark stored for it
  (`evidence_result_sha`), and the 3 items whose result no longer matches are left out instead of trained on.
- **Not covered yet.** Nothing compares today's metrics with a reference period to detect drift (for example
  a Kolmogorov-Smirnov test per metric over a rolling window). That would be a scheduled Cloud Run job; it was
  not built in Milestone 4.

### 2. Model performance: are the answers still good?

Live questions have no ground truth, so answer quality is measured offline on the benchmark and watched online
through indirect signals.

- **Offline, on the frozen test split.** `agent evaluate --split test` scores two things. Behaviour (whether
  the agent answered, answered partly, asked to clarify or refused, as expected) is compared directly, with no
  LLM involved. Answer text is graded by an LLM judge against each question's rubric (`--judge`). Every
  evaluation run is logged to W&B with the model, the data version and the split, so runs can be compared.
- **Champion and challenger.** The pipeline evaluates the deployed setup, the untuned base model and the tuned
  model on the same test split in the same run. The tuned model replaces the deployed answer step only if it
  beats the deployed setup there; the switch is one setting on the running service
  (on Cloud Run `gcloud run services update fomo-agent-api --region us-east1 --update-env-vars LLM_ANSWER_MODEL=<endpoint>,GCP_ANSWER_LOCATION=us`;
  on the GKE deployment the same two variables in [`k8s/overlays/gke/agent-api.env`](../k8s/overlays/gke/agent-api.env), then a rollout),
  and removing it switches back. "Beats" is a bar fixed before the result is seen: better rubric coverage with a
  95% CI above 0, behaviour no more than 5 points worse, no more red flags, under 5% failed items, in at least
  two runs ([`benchmark/evaluation/promotion_gate.md`](../benchmark/evaluation/promotion_gate.md),
  `python -m training.gate`). Neither run so far clears it, so the deployed answer model stays.
- **Online signals.** The request logs (layer 3) record the behaviour of every answer and the number of SQL
  attempts. A rise in errors, refusals or SQL retries after a data or model change is the signal to rerun the
  benchmark.
- **The judge can be wrong too.** The judge is itself an LLM call, so its scores have their own failure
  modes, and we read them with these limits in mind:
  - The judge runs on `LLM_MODEL` (gemini-3.8-flash), the same model as the deployed agent, so it may prefer
    answers written in its own style. This favours the deployed setup: a tuned model that still scores higher
    is a convincing result, while a small lead for the deployed setup is not.
  - The reference answers were written on a different data snapshot, so the judge checks whether the required
    points are covered and the listed mistakes avoided, not whether the numbers match.
  - A judge call can fail (quota, outage, a reply that is not JSON). Failed gradings are counted
    (`judge failed` in the report, `rubric/judge_failed` in W&B) instead of being dropped, so a run where many
    gradings failed cannot pass for a run on fewer questions. Agent errors are counted the same way
    (`n_agent_errors`).
  - Behaviour accuracy does not depend on the judge, so the two scores are read together. The judge prompt is
    fixed in code ([`src/agent/agent/rubric.py`](../src/agent/agent/rubric.py)) and the same for every model compared.
  - **Not covered yet.** We have not measured how often the judge agrees with a person grading the same
    answers; a hand-graded sample of the test split would give that number.

### 3. System health: is the service up and fast?

Every `POST /ask` writes one log entry. On Cloud Run it is a JSON line that Cloud Logging stores as `jsonPayload`
([`src/agent/agent/logs.py`](../src/agent/agent/logs.py)); locally it is a text line with the same summary. The
log-based metrics and alerts below were made for the Cloud Run service of Milestones 3 and 4
(`resource.type="cloud_run_revision"`); on GKE the `agent-api` container writes the same JSON lines to Cloud
Logging, and no metric or alert of `config/monitoring/` reads them.

| field | meaning |
|---|---|
| `behavior` | answer / partial / clarify / refuse / error |
| `latency_ms`, `steps_ms` | total time and time per step: `retrieve`, `schema`, `plan`, `query`, `retry`, `answer` |
| `llm_calls`, `sql_attempts`, `retrieved` | Gemini calls, SQL tries, documents retrieved |
| `error`, `answer_error`, `retrieval_error` | why the request failed or was degraded |
| `data_version`, `model`, `session_id`, `question_chars` | which data and model answered (the question text itself is not logged) |

Severity: `ERROR` when the agent failed, `WARNING` when the answer step or retrieval failed but a result was still
returned, `INFO` otherwise. `GET /health` reports the model, the retriever and whether the database is present.

Where to look: Cloud Console → Logging → Logs Explorer, or from a terminal:

```bash
F='resource.type="cloud_run_revision" AND resource.labels.service_name="fomo-agent-api" AND jsonPayload.event="ask"'
gcloud logging read "$F" --limit 20                                   # latest requests
gcloud logging read "$F AND severity>=ERROR" --limit 20               # failures only
gcloud logging read "$F AND jsonPayload.latency_ms>30000" --limit 20  # slow answers
gcloud logging read "$F AND jsonPayload.behavior=\"refuse\"" --limit 20   # refusals (layer 2 signal)
```

**Metrics and alerts as code.** [`config/monitoring/`](../config/monitoring/) holds two logs-based metrics built on
these entries and two alert policies on them, applied by [`scripts/setup_monitoring.sh`](../scripts/setup_monitoring.sh):

| resource | what it watches |
|---|---|
| metric `fomo_agent_ask_errors` | failed `/ask` requests: entries with severity `ERROR` (degraded `WARNING` answers are not counted) |
| metric `fomo_agent_ask_latency` | `latency_ms` of every request as a distribution, labelled by `behavior` (p50 / p95 / p99) |
| alert `fomo-agent-api: failed /ask requests` | any failed request within 5 minutes |
| alert `fomo-agent-api: slow /ask answers (p95 above 60 s)` | p95 latency above 60 s over 15 minutes |

```bash
scripts/setup_monitoring.sh plan     # the default; changes nothing: what apply would do, and each filter's matches
scripts/setup_monitoring.sh apply    # create or update them in place (rerun after editing a file; never duplicated)
scripts/setup_monitoring.sh status   # which of them exist
```

After `apply`, `status` lists all four; Monitoring → Metrics Explorer → `logging/user/fomo_agent_ask_latency` with
the 95th percentile shows the latency, and Monitoring → Alerting shows the two policies and any incident. A
logs-based metric counts only entries written after it exists. No notification channel is attached, so incidents
show in the console only; `ALERT_CHANNELS=projects/<p>/notificationChannels/<id>` on `apply` adds one (e-mail,
Slack). [`src/agent/tests/test_monitoring.py`](../src/agent/tests/test_monitoring.py) runs the metric filters on the
log lines the API really writes, so renaming a log field or changing a severity fails a test instead of silently
emptying a metric.

Cloud Run's own metrics (requests, latency, instance count, memory) are on the service's Metrics tab.

## Benchmark

Question sets, formats, scoring and versioning: [`benchmark/README.md`](../benchmark/README.md). The gold-SQL sets are
`benchmark/questions/questions_ms2.json` (the scaffold set, one group per category) and `benchmark/questions/questions_ms2_zun.json` (Zun
Cao's additions, same format and scoring: filter + sort + LIMIT, GROUP BY with a conditional count, per-package peak
day, a three-table join with a ratio, a window-function share change). `evaluate` reads one file per run, so each set is
filled and scored on its own with `--bench` and nothing is counted twice. Questions that need forks, pushes, merged
PRs or PyPI downloads, which the corpus's metrics export does not collect yet, carry a `disabled` reason and are
skipped (the report lists them). The gold SQL has only been run on the synthetic test
snapshot, and `expected_result` is still `TODO` in both (these Milestone 2 gold-SQL sets; the Milestone 3 sets below
are scored by the rubric judge on the frozen data version).

```bash
# on the frozen snapshot: fill expected_result once per gold-SQL file, then two members verify and sign verified_by
docker compose run --rm agent evaluate --fill-expected
docker compose run --rm agent evaluate --bench benchmark/questions/questions_ms2_zun.json --fill-expected
# score the agent (one report per file in benchmark/results/)
docker compose run --rm agent evaluate
docker compose run --rm agent evaluate --bench benchmark/questions/questions_ms2_zun.json
```

## Fine-tuning and experiment tracking (Milestone 3)

[`src/training/`](../src/training/README.md) fine-tunes Gemini on Vertex AI for the agent's **answer step** only:
planning and SQL stay on `gemini-3.8-flash` (checked by sqlguard and the gold results), and the tuned model
(LoRA supervised tuning of `gemini-3.5-flash`, the strongest model Vertex can still tune) writes the
answer text when `LLM_ANSWER_MODEL` points the agent at its endpoint (`GCP_ANSWER_LOCATION` for its region).
`python -m training split` freezes a train / validation / test split of every benchmark question
([`benchmark/splits/split_v1.json`](../benchmark/splits/split_v1.json): the team's hand-made sets are always test;
the 500-item agent-written set is split 70 / 10 / 20 by project, so no project is in both train and test).
`python -m training build` writes the Vertex tuning JSONL from the train and validation splits (353 + 50
examples, 94 of them follow-ups in a conversation; each one answer-step call of the agent: its answer prompt over the item's evidence results ->
`{"answer": <reviewed reference answer>}`), and `python -m training tune` uploads them, runs the tuning job and
logs it to Weights & Biases.

Both training and evaluation log to one W&B project (`$WANDB_PROJECT`, default `fomosavior`):

| run | command | logged |
|---|---|---|
| train | `uv run --project src/training python -m training tune` | hyperparameters, split version and data hashes, data artifact, job state, tuned model, loss curves from Vertex |
| eval | `uv run --project src/agent --group tracking python -m agent evaluate --bench <file> --agent workflow --split test --wandb` | accuracy overall, per behaviour and per category; rubric coverage and red flags with `--judge`; one table row per question |

The tune step also keeps its own record on disk, independent of W&B: `train.log` (every state change and curve
value with its time), `events.jsonl` (the same as JSON), `curves.json` and `tuning_record.json`, in
`data/training_runs/<run>/` and copied every minute to `gs://fomosavior-dvc-508704/training/<run>/logs/`. W&B gets
Vertex's curves (`vertex/*` against `vertex/step`) plus perplexity, epoch and the best validation loss. For
`gemini-3.5-flash`, Vertex keeps the curves in a `metrics.json` file it writes when the job ends (the job's
`gcs_metrics_uri`; the console shows tuning charts only for Gemini 2.5 and earlier). So these curves reach W&B when
the job ends, not while it runs. Both Milestone 3 runs used images built before the tune step read that file, so
their curves were copied in afterwards with `python -m training curves --job <job id> --wandb-run <run id>`.

Report scores on `--split test` only: the train and validation questions are what the model was tuned on.
`WANDB_API_KEY` logs in; `WANDB_MODE=offline` keeps a run on disk; `tune --dry-run` makes no GCP calls.
`python -m training evaluate [--answer-model M]` runs that evaluation on the frozen snapshot the benchmark was
written on, with the rubric judge, since only the answer text differs between answer models.

**Vertex AI Pipelines.** [`src/training/training/pipeline.py`](../src/training/training/pipeline.py) (KFP v2) chains it:
build the tuning data, run the tuning job, then evaluate the tuned endpoint; the deployed setup and the untuned
base model are evaluated at the same time as baselines. Every step runs the training image
([`src/training/Dockerfile`](../src/training/Dockerfile), also `docker compose run --rm training ...`), and each step
is one command of that image (`python -m training <step>`), so a step that fails on Vertex can be rerun locally.
`build` pushes the image to Artifact Registry; `run` describes the steps and their inputs with the Kubeflow
Pipelines DSL, compiles them to `src/training/pipeline.yaml` (generated, not in git) and submits that file
with the `fomo-pipeline` service account. Vertex AI then starts each step when its inputs are ready, which is
why the two baseline evaluations run while the model is being tuned:

```bash
scripts/run_pipeline.sh setup    # once: pipeline service account, W&B key into Secret Manager (needs WANDB_API_KEY)
scripts/run_pipeline.sh build    # training image -> Artifact Registry
scripts/run_pipeline.sh run      # compile + submit; prints the Vertex AI console link (costs: tuning + 3 judged evaluations)
uv run --project src/training --group pipeline python -m training pipeline compile   # pipeline.yaml only, offline
```


### Evaluation safety: a refused model stops the run

Every model call of `agent evaluate` goes through a circuit breaker
([`circuit.py`](../src/agent/agent/circuit.py)); `training evaluate` and the pipeline's three evaluation steps run
that same command. It was added on 2026-11-30. In Run 1 the baseline evaluations went on after the first `403`
and the tuned model's evaluation was refused on every question
([Run 1](#run-1-2026-11-11-project-fomo-ivy)); at that time the command returned exit code 0 whatever happened
to its model calls.

- **What stops a run.** A `403` from Gemini: a policy restriction ("Request rejected in accordance with our terms
  of use and policies", reported as `policy_restriction`) or any other permission error (`permission_denied`). The
  first one stops the run: the question in progress is not judged and no further question is sent. A `403` is
  never retried.
- **What does not.** Timeouts, quota errors (`429`), server errors and unusable replies. The run goes on as
  before; the report counts failed calls by kind (`model_calls`) and names them on the question (`model_errors`).
- **Exit code 3.** A complete run returns `0`. A run returns `3` when it stopped early, or when it finished but
  no model call succeeded. A pipeline evaluation step that is refused therefore fails instead of passing as an
  evaluation. Vertex AI still runs the pipeline's other steps (its default, fail-slow): the tuning job continues,
  and each later evaluation step stops at its own first refused call.
- **Partial report.** The report is still written (`benchmark/results/`, `--report-out`, W&B). Its `stopped`
  field is `null` after a complete run; otherwise it gives the reason, the step and the question where the run
  stopped, the error text and `not_run`, the questions without a score. `items` holds only the questions scored
  before the stop, so every score in such a report covers part of the benchmark. In W&B the run's name ends in
  `-stopped` and its state is failed, and `analyze_eval.py` names a partial report in its output.
- **`--limit N`** runs only the first N questions (of the split, when `--split` is given): a small check before
  a full run. The report carries `limit`; it is not a benchmark score.
- **`--max-llm-calls N`** stops the run, with exit code `3` and reason `call_budget`, once N model calls (agent
  and judge together) have been sent.

```bash
# both lines send real requests to Gemini (and the first one downloads the frozen snapshot from the bucket)
uv run --project src/training python -m training evaluate --limit 5 --no-wandb
uv run --project src/agent python -m agent evaluate --agent workflow --bench <file> --judge --max-llm-calls 100
```

These controls limit the requests that follow a restriction. They do not prevent a restriction: what triggered
the earlier ones is unknown ([known limitations](../docs/design.md#known-limitations)), and nothing here changes
what the agent sends to the model.

**Offline tests are not real evaluations.** The tests of this behaviour
([`test_eval_circuit.py`](../src/agent/tests/test_eval_circuit.py),
[`test_eval_stop.py`](../src/training/tests/test_eval_stop.py)) use scripted model functions and the SDK's own error
objects: no network call, no credentials, and they run in CI. They show that the code stops on a `403` shaped
like the ones recorded in November. A real evaluation is any `agent evaluate` or `training evaluate` run with
`FOMO_LLM=vertex` (the default) or `gemini`: it sends every question to Gemini, with `--limit` too. The breaker
has not been run against a live `403`.

### Milestone 3 runs: evidence and results

Two pipeline runs on Vertex AI, in order; each tuning run is tracked in W&B (project `fomosavior`).

#### Run 1 (2026-11-11, project `fomo-ivy`)

One full pipeline run, `fomosavior-finetune-20261111211816`, on Vertex AI Pipelines (project `fomo-ivy`, image
`training:9ed652f`). The team project's billing had stopped, so the run used a separate project; the bucket paths
are no longer hard-coded (`FOMO_BUCKET`, `TUNING_GCS_PREFIX`, `FOMO_SERVING` in
[`scripts/run_pipeline.sh`](../scripts/run_pipeline.sh)). All five steps ran to the end (the tuned model's evaluation
scored no question, see below).

**Training run tracked in W&B.** Tuning job `7498318557223059456` (gemini-3.5-flash, adapter size 4, 3 epochs,
272 train / 38 validation examples, 573,919 billable tokens) succeeded. W&B run `fomo-sft-split_v1-2b3c8e93`
records the config (data hashes, image and code version), the job state, the tuned model and endpoint.
Vertex wrote this job's loss curves to the job's `gcsMetricsUri` file rather than to an Experiment, so the console
shows no metrics and the tune step logged none during the run (`curve_values: 0` in the summary). `tune.py` now
reads that file as well, and `python -m training curves --job <job> --wandb-run <run>` copied the 28 steps into
the same run (raw file: [`docs/ms3/tuning_metrics.jsonl`](../docs/ms3/tuning_metrics.jsonl)). Validation loss fell
from 1.56 to 1.03 and validation next-token accuracy rose from 67.1% to 72.5%, with no sign of overfitting.

<table>
<tr>
<td width="50%"><img src="../docs/ms3/vertex_pipeline_run.png" alt="Run 1: Vertex AI pipeline run"></td>
<td width="50%"><img src="../docs/ms3/vertex_tuning_succeeded.png" alt="Run 1: Vertex tuning job succeeded"></td>
</tr>
<tr>
<td align="center">Run 1: Vertex AI pipeline run</td>
<td align="center">Run 1: Vertex tuning job succeeded</td>
</tr>
</table>
<table>
<tr>
<td width="50%"><img src="../docs/ms3/wandb_training_curves.png" alt="Run 1: W&B training curves"></td>
<td width="50%"><img src="../docs/ms3/wandb_run_overview.png" alt="Run 1: W&B run overview"></td>
</tr>
<tr>
<td align="center">Run 1: W&B training curves</td>
<td align="center">Run 1: W&B run overview</td>
</tr>
</table>

**Evaluation.** Results, method and limits: [`benchmark/evaluation/README.md`](../benchmark/evaluation/README.md).
Before scoring, 30 of the 85 test questions were audited against the data ([`benchmark/audit/`](../benchmark/audit/README.md)):
0/30 factual errors, 8/30 need a fix, and the behaviour score contradicted the agent's prompt on clarify items,
so `agent evaluate` now also reports a lenient score (`result_lenient`). On the 65 test questions that ran cleanly
in both runs, the untuned base model writes worse answers than the deployed answer model (rubric coverage
0.18 vs 0.24, paired difference -0.063, 95% CI [-0.115, -0.012]); behaviour accuracy is the same for both
(54% vs 55%) because the planner, not the answer model, chooses it, and the largest error is the planner refusing
29% of answerable questions. During the run Google Cloud restricted Gemini access on the project (automated
policy flag, appeal filed): 20 test questions failed with `403` and are excluded from the paired comparison, and
the tuned model's evaluation returned `403` on every question, so it is not scored yet.

#### Run 2 (2026-11-12, team project `ac215-508704`)

After Gemini access on the team project was restored, the pipeline ran again there
(`fomosavior-finetune-20261112175208`, image `training:e04eebb`), with the content filter on every prompt
([`content_filter.py`](../src/agent/agent/content_filter.py)) and the larger tuning set (353 train / 50 validation
examples, 94 of them follow-ups in a conversation; 681,143 billable tokens). Tuning job `8951767376026664960`
(gemini-3.5-flash, adapter size 4, 2 epochs, `us`) succeeded after 22 steps (11 per epoch); W&B run
`fomo-sft-split_v1-72c0da6c` holds its config, job state, tuned model and endpoint, and the curves (copied in
from the job's `metrics.json`, kept in [`docs/ms3/tuning_metrics_20261112.jsonl`](../docs/ms3/tuning_metrics_20261112.jsonl)):

| metric (Vertex) | step 1 | step 22 |
|---|---|---|
| train_total_loss | 1.570 | 1.133 |
| eval_total_loss (validation set) | 1.555 | 1.083 |
| train_fraction_of_correct_next_step_preds | 0.669 | 0.714 |
| eval_fraction_of_correct_next_step_preds | 0.673 | 0.716 |

Training and validation loss fall together, so 2 epochs did not overfit.

<p align="center"><img src="../docs/ms3_evidence/vertexai_finished.png" alt="Run 2: Vertex AI pipeline run, 5/5 steps completed" width="760"><br>
Run 2: Vertex AI pipeline run, 5/5 steps completed (tune took 2 h 47 min; output: the tuned endpoint)</p>

<table>
<tr>
<td width="50%"><img src="../docs/ms3_evidence/wandb_training_curves_20261112.png" alt="Run 2: W&B training curves"></td>
<td width="50%"><img src="../docs/ms3_evidence/wandb_run_overview_20261112.png" alt="Run 2: W&B run config and summary"></td>
</tr>
<tr>
<td align="center">Run 2: W&B training curves</td>
<td align="center">Run 2: W&B run config and summary</td>
</tr>
</table>

All three evaluations finished with no `403` (85 test questions, rubric judge `gemini-3.8-flash`; 2, 1 and 2
questions timed out with `504`). Only the model that writes the answer differs between them:

| answer model | behaviour accuracy | rubric coverage | items passed | red flags |
|---|---|---|---|---|
| deployed setup (`gemini-3.8-flash`) | 0.494 | 0.306 | 14 / 85 | 12 |
| untuned base (`gemini-3.5-flash`) | 0.494 | 0.320 | 14 / 85 | 9 |
| tuned `gemini-3.5-flash` (this run's endpoint) | 0.482 | 0.283 | 9 / 85 | 11 |

Paired over the questions graded in both runs, the tuned model's rubric coverage is 0.041 lower than the untuned
base (n = 82, 95% bootstrap CI [-0.073, -0.010]) and 0.028 lower than the deployed setup (n = 81, CI [-0.060, +0.003]).
So this first tuning run does not improve the answers, and the deployed service keeps `gemini-3.8-flash`. Behaviour
accuracy barely moves because the planner, not the answer model, chooses the behaviour. Likely reasons, to test
next: the reference answers the model was tuned on are mostly longer than the 120 words the answer prompt allows,
and 353 examples over 2 epochs is a small run.

## Tests


**Strategy.** Every test runs offline, with no credentials: GitHub, Hacker News, Gemini and GCS are replaced by fakes
(a fake GitHub/HN server for the corpus, scripted or fake LLMs for the agent, a synthetic metrics database built from
the corpus's schema). Three levels:

| Level | What it checks | Where |
|---|---|---|
| Unit | single functions and components: chunking, index scope, SQL guard, content filter, rank fusion for hybrid retrieval, split rules, tuning file format, each React component | [`src/rag/tests/test_chunker.py`](../src/rag/tests/test_chunker.py), [`test_scope.py`](../src/rag/tests/test_scope.py), [`src/agent/tests/test_agent.py`](../src/agent/tests/test_agent.py), [`test_content_filter.py`](../src/agent/tests/test_content_filter.py), [`test_hybrid.py`](../src/agent/tests/test_hybrid.py), [`src/training/tests/test_training.py`](../src/training/tests/test_training.py), [`src/frontend/src/test/components.test.jsx`](../src/frontend/src/test/components.test.jsx) |
| Integration | several components together: the corpus pipeline against a fake GitHub/HN and a temp DuckDB; the agent workflow (plan, SQL, answer, memory); the HTTP APIs through FastAPI's TestClient; the agent's retrievers against the rag package; the page with its API client, the network faked; the demo stack's definition and its start scripts (Bash, PowerShell) against a stand-in `docker`; the same scripts starting the default stack in sample and normal mode (which database the agent is given, a missing database) | [`src/corpus/tests/test_corpus.py`](../src/corpus/tests/test_corpus.py), [`test_workflow.py`](../src/agent/tests/test_workflow.py), [`src/agent/tests/test_api.py`](../src/agent/tests/test_api.py), [`src/rag/tests/test_api.py`](../src/rag/tests/test_api.py), [`test_agent_contract.py`](../src/rag/tests/test_agent_contract.py), [`src/frontend/src/test/App.test.jsx`](../src/frontend/src/test/App.test.jsx), [`test_demo.py`](../src/agent/tests/test_demo.py), [`test_startup.py`](../src/agent/tests/test_startup.py) |
| System (end to end) | the running containers. Browser tests against the demo stack (browser → frontend → agent-api → database): answer with table and SQL, clarify then reply, refuse, answer from a README with its source, new chat, API health. A retrieval check of the default stack with the fake LLM: `agent-api` retrieves from `rag-api`, and the frontend container serves the page. Since Milestone 5 the browser tests also cover the page's layout and the trends page with its projection (45 tests), and run against a kind cluster too | [`src/frontend/e2e/app.spec.js`](../src/frontend/e2e/app.spec.js), [`layout.spec.js`](../src/frontend/e2e/layout.spec.js), [`projection.spec.js`](../src/frontend/e2e/projection.spec.js), [`scripts/e2e_local.sh`](../scripts/e2e_local.sh) |

**Tools.** Python: pytest, pytest-cov, Hypothesis (corpus), FastAPI TestClient; ruff for linting. Frontend: Vitest
with Testing Library (jsdom), Playwright (Chromium) for the end-to-end tests, ESLint for linting.

**CI** ([`.github/workflows/test.yml`](../.github/workflows/test.yml)) runs on every pull request and on every push to
`main` and the milestone branches. It has eight jobs that do not depend on each other (eleven job runs, because
`test` is a matrix of four services); `infra` and `kubernetes` came with Milestone 5. It has no deployment step and
uses no secrets: deployment is the separate workflow [`deploy.yml`](../.github/workflows/deploy.yml)
([Milestone 5](#milestone-5-kubernetes-cicd-and-one-command-deployment)).

| Job | What it runs |
|---|---|
| `lint` | `uvx ruff@0.17.5 check src infra` |
| `test` (`corpus`, `rag`, `agent`, `training`) | the service's suite with coverage; fails under 50% (70% since Milestone 5); writes the coverage table to the job summary and uploads `coverage.xml` |
| `compose` | validates the stack definition with `.env.example` as `.env`, then builds every image |
| `frontend` | `npm ci`, ESLint, Vitest and the production build, on Node 22 |
| `e2e` | starts the demo stack and runs the Playwright tests in Chromium; uploads the report when a test fails |
| `e2e-retrieval` | `bash scripts/e2e_local.sh --down`: the default stack with the fake LLM and a sample index |
| `infra` | the infrastructure suite with coverage (the Pulumi program against mocks, the rendered manifests, the deploy script against stand-ins, the two workflows read as data); fails under 70% |
| `kubernetes` | the app on a kind cluster inside the runner (`scripts/k8s_local.sh up`), its checks, the browser tests, the scaling demonstration and the failure drills |

**Suites and coverage**, measured on 2026-11-24 (the current figures, for the final `main`, are in
[`docs/testing.md`](../docs/testing.md)) with the start-up tests of
[`test_startup.py`](../src/agent/tests/test_startup.py) included, on Windows and again on Linux in a git clone of the
repository, with the commands CI runs. These are local runs; the result of each CI run is on the repository's
Actions page.

| Suite | Test files | Tests | Line coverage | Gate in CI |
|---|---|---|---|---|
| [`src/agent`](../src/agent/tests/) (the API and backend) | 19 | 250 | 93% | 50% |
| [`src/rag`](../src/rag/tests/) | 13 | 74 | 96% | 50% |
| [`src/corpus`](../src/corpus/tests/) | 2 | 57 | 95% | 50% |
| [`src/training`](../src/training/tests/) | 4 | 47 | 92% | 50% |
| [`src/frontend`](../src/frontend/src/test/), Vitest | 3 | 21 | not measured | none |
| browser end to end, Playwright | 1 | 6 | not applicable | none |
| retrieval end to end, `scripts/e2e_local.sh` | 1 script | 5 checks | not applicable | none |

The [evaluation circuit breaker](#evaluation-safety-a-refused-model-stops-the-run) of 2026-11-30 added tests to two
of these suites after that measurement: `src/agent` then had 289 tests in 20 files at 95.3% line coverage, and
`src/training` 49 tests in 5 files at 92.5%. These two numbers were measured on Windows only (Python 3.12).

**Run them yourself** (each line from the repository root; needs [uv](https://docs.astral.sh/uv/) and Node 22):

```bash
uvx ruff@0.17.5 check src                                    # Python lint
cd src/agent && uv run --locked pytest -q tests --cov=agent --cov-report=term --cov-fail-under=70   # same for corpus, rag (--cov=<service>)
cd src/training && uv run --locked --group pipeline pytest -q tests --cov=training --cov-report=term --cov-fail-under=70
cd src/frontend && npm ci && npm run lint && npm test && npm run build   # frontend lint, unit and integration tests, build
```

End-to-end: start the demo stack, then run Playwright from `src/frontend`:

```bash
./scripts/run_all.sh --demo       # or, as CI does: docker compose -f docker-compose.demo.yml up -d --build --wait
cd src/frontend && npx playwright install chromium && npm run test:e2e
./scripts/run_all.sh --demo-down  # from the repository root afterwards
```

Retrieval path: `scripts/e2e_local.sh` starts `rag-api`, `agent-api` and `frontend` from the main compose file with
the offline fake LLM and a synthetic metrics database, asks one question through `POST /ask`, and checks that the
agent retrieved chunks from the retrieval service and that the web app is served. It needs only Docker and runs in CI
as the `e2e-retrieval` job. The log is written to `data/logs/e2e_local.log`.

```bash
bash scripts/e2e_local.sh --down     # Git Bash on Windows: MSYS_NO_PATHCONV=1 bash scripts/e2e_local.sh --down
```

The script writes into `data/`: it replaces `data/fake.duckdb` and, when `data/vector_db` holds no index, builds
one from four sample documents. With `--down` it stops the default stack when it is done.

## Milestone 3 deliverables, item by item

| Course deliverable | Where it is |
|---|---|
| 1. Experiment tracking with W&B | project `fomosavior`: train runs log config, data hashes, job state and Vertex's loss and accuracy curves; eval runs log accuracy, rubric scores and one row per question ([Fine-tuning and experiment tracking](#fine-tuning-and-experiment-tracking-milestone-3), [`tune.py`](../src/training/training/tune.py), [`tracking.py`](../src/agent/agent/tracking.py)); screenshots: [curves](../docs/ms3_evidence/wandb_training_curves_20261112.png), [overview](../docs/ms3_evidence/wandb_run_overview_20261112.png) |
| 1. Serverless training on Vertex AI, one reproducible run | LoRA supervised tuning of `gemini-3.5-flash` on Vertex AI; two successful runs, each pinned by its image tag, split version and data sha256 ([Milestone 3 runs](#milestone-3-runs-evidence-and-results)); reproduce with `scripts/run_pipeline.sh build && scripts/run_pipeline.sh run` or `python -m training build && python -m training tune` |
| 2. Serverless deployment (Cloud Run), how to redeploy | `agent-api` and `frontend` on Cloud Run, public: https://fomo-frontend-ob5msenqia-ue.a.run.app, https://fomo-agent-api-ob5msenqia-ue.a.run.app ([Deploy to Cloud Run](#deploy-to-cloud-run-milestone-3), [`scripts/deploy_cloudrun.sh`](../scripts/deploy_cloudrun.sh)); service status: [`cloudrun_status.txt`](../docs/ms3_evidence/cloudrun_status.txt), [`curl_health.json`](../docs/ms3_evidence/curl_health.json) |
| 3. ML workflow on Vertex AI Pipelines | build tuning data -> tune -> evaluate tuned model, with the deployed setup and the base model as baselines ([`pipeline.py`](../src/training/training/pipeline.py), [`scripts/run_pipeline.sh`](../scripts/run_pipeline.sh)); run screenshot: [`docs/ms3/vertex_pipeline_run.png`](../docs/ms3/vertex_pipeline_run.png) |
| 4. Production monitoring, how to access logs | one structured Cloud Logging entry per request, log-based metrics and alert policies, data checks, model scores per run ([Monitoring](#monitoring): `gcloud logging read` commands; [`logs.py`](../src/agent/agent/logs.py), [`scripts/setup_monitoring.sh`](../scripts/setup_monitoring.sh)); sample: [`cloud_logging.txt`](../docs/ms3_evidence/cloud_logging.txt); alerting setup: [`monitoring_setup.txt`](../docs/ms3_evidence/monitoring_setup.txt) |
| 5. Working API: documented and tested | `POST /ask`, `GET /health`, `DELETE /sessions/{id}`, schemas at `<API URL>/docs` ([Deploy to Cloud Run](#deploy-to-cloud-run-milestone-3), [`api.py`](../src/agent/agent/api.py)); tests: [`test_api.py`](../src/agent/tests/test_api.py), [`test_serving.py`](../src/agent/tests/test_serving.py), [`test_monitoring.py`](../src/agent/tests/test_monitoring.py) |
| Evaluation scores | run 2 (2026-11-12, 85 test questions), behaviour accuracy / rubric coverage: deployed setup 0.494 / 0.306, untuned base 0.494 / 0.320, tuned model 0.482 / 0.283 ([table](#run-2-2026-11-12-team-project-ac215-508704)); run 1 with paired comparison and confidence intervals: [`benchmark/evaluation/README.md`](../benchmark/evaluation/README.md); per-question results in the W&B eval runs |
| Changes since Milestone 2 | [What changed since Milestone 2](#what-changed-since-milestone-2) |
| Evidence of a running system | a training run in W&B and the deployed service answering a request: [Milestone 3 runs](#milestone-3-runs-evidence-and-results), [`docs/ms3_evidence/`](../docs/ms3_evidence/) ([`curl_ask.png`](../docs/ms3_evidence/curl_ask.png), [`app_answer.jpg`](../docs/ms3_evidence/app_answer.jpg)) |

## Milestone 3 checklist

- [x] fine-tuning component [`src/training/`](../src/training/README.md): split, tuning data (single-turn and follow-up), Vertex LoRA tuning, W&B logging
- [x] Vertex AI pipeline (build data -> tune -> evaluate tuned model and two baselines): [`pipeline.py`](../src/training/training/pipeline.py), [`scripts/run_pipeline.sh`](../scripts/run_pipeline.sh)
- [x] `agent-api` and `frontend` on Cloud Run ([Deploy to Cloud Run](#deploy-to-cloud-run-milestone-3)); API documented and tested (`test_api.py`, `test_serving.py`)
- [x] monitoring in three layers ([Monitoring](#monitoring)); Cloud Logging sample, health and `/ask` responses from the deployed service in [`docs/ms3_evidence/`](../docs/ms3_evidence/)
- [x] benchmark: 500 single-turn questions + 150 multi-turn conversations on a frozen data version, fixed split `split_v1`
- [x] content filter on every prompt (serving, evaluation, tuning data)
- [x] two pipeline runs with successful Vertex tuning jobs tracked in W&B (all five steps in both), loss curves and screenshots in [`docs/ms3/`](../docs/ms3/) and [`docs/ms3_evidence/`](../docs/ms3_evidence/) ([Milestone 3 runs](#milestone-3-runs-evidence-and-results)); deployed vs base answer models compared on the test split ([`benchmark/evaluation/`](../benchmark/evaluation/README.md))
- [x] the tuned model's scores: run 2 scored it against both baselines on the test split ([Run 2](#run-2-2026-11-12-team-project-ac215-508704)); run 1's evaluation of its tuned model returned `403` (Gemini access on that project restricted)
- [x] screenshots of the deployed service answering a request: [`docs/ms3_evidence/curl_ask.png`](../docs/ms3_evidence/curl_ask.png), [`docs/ms3_evidence/app_answer.jpg`](../docs/ms3_evidence/app_answer.jpg)

Milestone 2's checklist is on the `milestone2` branch; its deliverables table above still applies.

At the end of Milestone 3 this section listed three plans for Milestone 4. What became of them:

- **A CI/CD workflow that redeploys on merge.** The CI half exists: [`test.yml`](../.github/workflows/test.yml) lints,
  tests with a coverage gate, builds the images and runs two end-to-end checks ([Tests](#tests)). It does not
  deploy. Continuous deployment is planned for Milestone 5.
- **Cloud Run jobs for the daily pipeline.** One Cloud Run job builds the vector index
  (`scripts/deploy_rag.sh index-job`). The daily corpus pipeline still runs as a daemon on the VM.
- **A learned refresh scheduler.** Not built.

What Milestone 4 delivered is in [Milestone 4](#milestone-4-what-was-added-and-where-it-is), and the next steps
are in [`docs/design.md`](../docs/design.md#future-work).

## Solution and technical architecture

The current design of the application (Milestone 4), with the retrieval service and the three ways the stack
runs, is described in [`docs/design.md`](../docs/design.md). The diagrams below show how the system was built up in
Milestones 2 and 3.

**Solution architecture**: who does what (process), the containers that do it (execution), and where things are kept (state).

<p align="center"><img src="../img/solution_architecture.svg" alt="Solution architecture" width="900"></p>

**Technical architecture**: how the pieces are deployed on GCP and talk to each other (ports, credentials, data paths).

<p align="center"><img src="../img/technical_architecture.svg" alt="Technical architecture" width="900"></p>

The agent has two inputs from the same corpus: **text** (docs.jsonl via retrieval, the vector store via rag) for
"what is X", and **numbers** (fomo.duckdb, via SQL it writes itself) for "what is hot / how many stars / releases /
since when"; the hot ranking is `repo_trends` there, not hot.json. Both are produced ahead of time by the daily pipeline; the agent never calls GitHub itself.

The two diagrams above show the Milestone 2 system: the data pipeline and the services on the VM. Milestone 3 adds
the serving path on Cloud Run and the training path on Vertex AI, around the same bucket:

```mermaid
flowchart LR
  user([User or TF]) --> fe["Cloud Run: fomo-frontend"]
  user --> api
  fe -->|POST /ask| api["Cloud Run: fomo-agent-api"]
  api -->|"plan, SQL, answer"| gem["Vertex AI: gemini-3.8-flash"]
  api -->|"one JSON log entry per request"| log["Cloud Logging, log-based metrics, alerts"]
  vm["VM: corpus daemon"] -->|"daily data version"| bucket[("GCS bucket: serving/, training/, pipeline-root/")]
  bucket -->|"newest data at startup"| api
  subgraph pipe ["Vertex AI Pipelines: training image"]
    build[build tuning data] --> tune["tune: LoRA SFT of gemini-3.5-flash"] --> evt[evaluate tuned]
    evd[evaluate deployed]
    evb[evaluate base]
  end
  bucket --> pipe
  tune --> wandb["W&B: train run, loss curves"]
  evt --> wandb2["W&B: eval runs"]
  evd --> wandb2
  evb --> wandb2
  tune -.->|"tuned endpoint, if it scores better (LLM_ANSWER_MODEL)"| api
```
