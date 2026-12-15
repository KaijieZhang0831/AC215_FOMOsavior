# Milestone 5 evidence

Outputs of commands that were actually run, kept as text. Each file starts with what was run, at which commit
and when. The `gke_*` and `cd_*` files of the first two tables are from the real cluster of 2026-12-12
([`../deployment.md`](../deployment.md)); screenshots of the console for the video belong next to them and are
not taken yet.

## On GKE (2026-12-12, project `ac215-508704`, cluster `fomo`, code of commit `c1bb58f`)

The app answered with the offline fake LLM throughout: no model was called, and what these files show about
answers is that the path works, not how good a real model's answers are. The address in them is the cluster's
load balancer, which became the showcase's public address (the QR code leads to it; see the README's status).

| File | Command | What it shows |
|---|---|---|
| [`gke_deploy.txt`](gke_deploy.txt) | `scripts/deploy_gke.sh deploy` | **the deployment itself**, 08:26 to 08:38 UTC: the check, Pulumi creating 22 resources (4 min 52 s), three images built, the manifests applied, every rollout finished, 9 of 9 checks. The builds' own logs are left out |
| [`gke_cluster.txt`](gke_cluster.txt) | `gcloud container clusters describe`, `kubectl version`, `kubectl get nodes` | Autopilot cluster `fomo`, `us-east1`, Kubernetes 1.36.6, Workload Identity on, two nodes |
| [`gke_workloads.txt`](gke_workloads.txt) | `kubectl get deployments,pods,services,networkpolicies,endpointslices,events`, `kubectl rollout status` | three Deployments ready (frontend 2, agent-api 1, rag-api 1), no restart; only the frontend is a LoadBalancer; what each pod requests; the events of the first start |
| [`gke_data.txt`](gke_data.txt) | pod logs, `/api/health`, `rag-api`'s `/health`, the database read-only | the data both pods downloaded with their own identities: data version `fa1124059b1db141` (daily metrics up to 2026-10-28) and the vector index of 2026-11-21, 139,307 chunks |
| [`gke_safety.txt`](gke_safety.txt) | `kubectl exec`, `gcloud ... get-iam-policy`, `pulumi stack output` | `FOMO_LLM=fake` in the cluster's setting, in the pod and in `/api/health`; the request limits in force; no key and no Kubernetes token in any pod; each pod's Google identity; no role on Vertex AI for any account of the deployment; both network policies enforced |
| [`gke_verify.txt`](gke_verify.txt) | `scripts/deploy_gke.sh verify`, then `curl` | 9 of 9 again; what the proxy forwards and refuses; one fake-LLM question with its data window and five retrieved chunks; the request limit through the load balancer (10 accepted, the 11th gets 429, a made-up `X-Forwarded-For` does not help) |
| [`gke_scale_demo.txt`](gke_scale_demo.txt) | `scripts/deploy_gke.sh scale-demo` | **scaling on GKE**: frontend 2 -> 4 -> 2, the pods before, during and after, and 753 of 753 requests answered meanwhile |
| [`gke_resources.txt`](gke_resources.txt) | two read-only listings of the project, before and after | everything the deployment added to the project, and what it left as it was: the Cloud Run services and the data in the bucket |

## The same cluster after 2026-12-12

| File | From | What it shows |
|---|---|---|
| [`gke_budgets.txt`](gke_budgets.txt) | GitHub's API (`deploy` runs 9 and 10), `kubectl`, Cloud Logging (pod events and the cluster autoscaler's decisions), a probe from outside | **the disruption budgets on GKE** (2026-12-12): created by run 9; until the next rollout no event ended or disturbed a pod of the app, and the autoscaler named the budgets as its reason to keep the nodes of `agent-api` and `rag-api`. The probe has a gap from 12:43 to 19:23 UTC (the laptop slept) |
| [`gke_final_rollout.txt`](gke_final_rollout.txt) | GitHub's API (`tests` run 145, `deploy` runs 23 and 24), `kubectl`, `gcloud`, `curl`, a browser, Cloud Monitoring | **the final rollout** (2026-12-15): `a6be493` rolled out by hand while continuous deployment was frozen (the switch on for about ten seconds), the cluster before and after (real model, data release, limits and address unchanged), the live pages checked in a browser without a question being asked, and no model call |

## Continuous deployment (2026-12-12, GitHub Actions and the same cluster)

Switched on at 09:38 UTC. These files are from the first two pushes that were rolled out with no person in
between (commits `54d2376` and `bf2cd05`) and from what was tried around them, and one is from the third
(`40ea66a`) and the half hour after it. The fake LLM answered throughout. Job logs are shown without
docker's own build output and without the runner's time stamps.

| File | From | What it shows |
|---|---|---|
| [`cd_first_run.txt`](cd_first_run.txt) | GitHub's API: `tests` run 115, `deploy` run 5, the deploy job's log | **the first automatic rollout**: 11 of 11 test jobs, then the deploy job step by step: the guard, the sign-in with GitHub's OIDC token (no key), the check as the deploy identity, three images built and pushed with their digests, the apply (Services unchanged), the three rolling updates, 11 of 11 checks. 4 min 7 s |
| [`cd_second_run.txt`](cd_second_run.txt) | the same for `tests` run 116 and `deploy` run 7 | the second one, for the commit that fixes what the first log showed (no "uncommitted changes" line any more). 4 min 8 s |
| [`cd_cluster.txt`](cd_cluster.txt) | `kubectl`, `gcloud artifacts docker images describe`, a probe from outside | **does the cluster run what was pushed**: images by tag and by digest before, after run 5 and after run 7, each compared with the repository's digest; the rollout history; the unchanged address and model setting; the answers of `/healthz` and `/api/health` during both rollouts (355 of 355, 469 of 469); workloads, loaded data (139,307 chunks) and identities afterwards |
| [`cd_third_run.txt`](cd_third_run.txt) | GitHub's API: `tests` run 117, `deploy` run 8, the job's log; `kubectl`, `gcloud artifacts docker images describe`, `gcloud logging read`, `gcloud compute regions list` | **the third automatic rollout, and what followed it**: the job step by step and its 11 checks (4 min 48 s); the pods running the digests it pushed; then every pod of the app that the cluster autoscaler deleted that day (seven times a frontend pod, three times `agent-api`, all three within 24 minutes of this rollout), the autoscaler's own log of those decisions and of the node count, `agent-api`'s events, and what of it is measured and what is not; the region's disk quota with four nodes (480 of 500 GB) and with two (280) |
| [`cd_guards.txt`](cd_guards.txt) | `deploy` run 4 run again, `deploy` run 6 started by hand | an old run rolls out nothing (every step after the guard skipped; no image exists for its commit); a run by hand asks for the tests' result first, then finds nothing to build and nothing to change |
| [`cd_exposure.txt`](cd_exposure.txt) | connection attempts from outside, `gcloud compute firewall-rules list`, `curl`, two listings of the project, GitHub's API | what answers from the internet (port 80 of the load balancer only); the proxy's routes and the request limit on the rolled-out version; what a visitor gets back for a question (shape only); how the old Cloud Run services are exposed; what the two rollouts changed in the project (six images, nothing else); the repository's three variables and its environment |

## Before the deployment, and on a local cluster

| File | Command | What it shows |
|---|---|---|
| [`local_up.txt`](local_up.txt) | `scripts/k8s_local.sh up` | the manifests applied to a local Kubernetes cluster (kind), every pod ready |
| [`local_test.txt`](local_test.txt) | `scripts/k8s_local.sh test` | 28 checks: the page, the API through the frontend's proxy, one question of each kind, what is not reachable from outside, the network policies, no credentials in the pods |
| [`local_playwright.txt`](local_playwright.txt) | `npx playwright test` against the cluster | the six browser tests of `src/frontend/e2e` pass through the Kubernetes deployment |
| [`local_scale_demo.txt`](local_scale_demo.txt) | `scripts/k8s_local.sh scale-demo` | **scaling**: frontend 1 -> 3 -> 1 replicas, the pods before, during and after, and 300 of 300 requests answered meanwhile |
| [`local_failures.txt`](local_failures.txt) | `scripts/k8s_local.sh failures` | a deleted pod is replaced; `agent-api` is replaced under load with no failed request; a rollout to a missing image leaves the old pod serving and is undone; without the retrieval service questions are still answered |
| [`local_limits.txt`](local_limits.txt) | `scripts/k8s_local.sh limits` | the request limit of `POST /api/ask` through the proxy: 429 with `Retry-After`, and a made-up `X-Forwarded-For` does not get around it |
| [`local_status.txt`](local_status.txt) | `scripts/k8s_local.sh status` | Deployments, pods, Services and network policies afterwards |
| [`local_budgets.txt`](local_budgets.txt) | `kubectl get poddisruptionbudgets`, two eviction requests, then the checks above again | **the disruption budgets** of `agent-api` and `rag-api`, added after the files above: no disruption allowed, an eviction of either pod refused (429) and the pods untouched, an eviction of the frontend pod acceptable; every check of the CI job passes with the budgets in place (a later run than the other `local_*` files, Kubernetes 1.37.0) |
| [`pulumi_preview_offline.txt`](pulumi_preview_offline.txt) | `pulumi preview` in `infra/` | the real Google provider accepts the program: 22 to create. Run with a local state, no credentials and the network closed, so it reached nothing |
| [`gke_check_readonly.txt`](gke_check_readonly.txt) | `scripts/deploy_gke.sh check` | read-only against the project on 2026-12-12: every tool present, project active, billing on, data version and vector index present (139,307 chunks), 8 external addresses free, no cluster yet, three Cloud Run services still public |
| [`local_retrain.txt`](local_retrain.txt) | `python -m training.retrain check`, `decide`, their tests | **the retraining trigger and the promotion gate**, offline: retraining is due since commit `0d1a0ff` (the tuning files' hash changed), and on the reports we have the gate keeps the deployed answer model. Run on a Mac with `FOMO_LLM=fake`; no model call, no pipeline, no cloud |
| [`gke_plan_readonly.txt`](gke_plan_readonly.txt) | `scripts/deploy_gke.sh plan` | read-only: the same check, then `pulumi preview` with the project's credentials against an empty state on the laptop: 22 to create, no error; the three images that would be built and the Kubernetes objects that would be applied. Nothing was created |

All of the `local_*` files come from one run on a Windows laptop (Docker Desktop, kind 0.33, Kubernetes
1.37.0) on 2026-12-12, after the review fixes, with synthetic data and the offline fake LLM: no model was
called and no cloud project was involved. (An earlier run of the same checks, on Kubernetes 1.36.4 before
those fixes, gave the same results; its files are in this folder's history.)
To repeat them: `scripts/k8s_local.sh up`, then the command in each file's third line.

## Demand feedback loop (offline, made-up data)

| File | Command | What it shows |
|---|---|---|
| [`demand_sample.txt`](demand_sample.txt) | `python -m training.demand sample`, then `report --since 7d --db --hot --html` | the developers' report on a made-up 30-day log over the corpus's areas: counts for the last 7 days, refusals and partial answers, the terms rising against the 7 days before (world-models 0 -> 10), and the feedback: which areas and keywords got unhelpful answers, with the latest comments, possible data gaps |
| [`../../src/frontend/public/trends.html`](../../src/frontend/public/trends.html) | the same command's `--html`, with `--projection` since 2026-12-14 | the page for users ("Question trends") that the main page shows at its foot: keyword or area cloud over the past 24 hours, 3 or 7 days; a 30-day timeline to hover through; a word's trend and its most-starred repos on click; the most cited posts; and, behind a switch that is off by default, the projection of the followed word's questions |
| [`projection_backtest.txt`](projection_backtest.txt) | `python -m training.forecast backtest` on the same made-up log | **the projection's choice of method** (added after the showcase, re-run after the final review): a rolling-origin backtest of naive, seasonal naive, the 7-day mean, exponential smoothing and damped Holt, with the mean of all days as a reference; MAE and RMSE of the next 1, 3 and 7 days' totals, for keywords and areas. The mean of all days has the lowest error at every horizon; exponential smoothing is selected by a product rule (it must follow a change) set after the first run. The coverage of the nominal 80% interval for each window the page shows, 1 to 7 days ahead, decides whether the page shows a band (keywords yes, areas no) |

No model and no cloud were called; the repo lists come from data release `v3-20261213-d8896748` (structured data to 2026-12-13: its `fomo.duckdb` opened read-only, and the `hot.json` of the corpus run `23404f279c185388` it was built from); the log is made up (`"sample": true` on every entry), so these files show
that the report works, not what real users ask ([design](../design.md#demand-feedback-loop-milestone-5-designed-partly-built)).
The backtest's numbers in particular check the method on simulated questions; they are not evidence of how well
real demand can be predicted, and the same log chose the method and checked its intervals (no held-out data)
([design](../design.md#projection-of-question-counts-prototype-added-after-the-showcase)).

## The page for the showcase (local preview)

Screenshots of the redesigned page, taken on 2026-12-14 with headless Chromium from a local run: the agent with
the **fake LLM** (`FOMO_LLM=fake`; its answers start with `[fake LLM]` and no real model was called), the metrics
of data release `v3-20261213-d8896748`, and keyword search over the reviewed documents of 2026-10-28
(`FOMO_RETRIEVER=corpus`). The vector index (`rag-api`) was not running, so retrieval in this run is weaker than
the cluster's hybrid retrieval: the pictures show the page's layout, not answer quality, and they are not
screenshots of the cluster.

| File | What it shows |
|---|---|
| [`ui/home_desktop_dark.png`](ui/home_desktop_dark.png) | home page at 1440 px, dark theme: the slogan over the pixel field, the question field with the logo's face, the example chips, the data strip |
| [`ui/home_desktop_light.png`](ui/home_desktop_light.png) | the same in the light theme (the header keeps the logo's dark ground) |
| [`ui/answer_desktop_dark.png`](ui/answer_desktop_dark.png) | an answer with its result table, and what it is based on beside it, the SQL opened |
| [`ui/trends_desktop_dark.png`](ui/trends_desktop_dark.png) | the question-trends page: the "Demo data" note, the ranked view and the word followed |
| [`ui/areas_desktop_dark.png`](ui/areas_desktop_dark.png) | Browse areas by default: category tabs and the first nine areas |
| [`ui/home_mobile_dark.png`](ui/home_mobile_dark.png) | home page on a 390 px phone: logo, introduction and question box on the first screen |
| [`ui/answer_mobile_dark.png`](ui/answer_mobile_dark.png) | an answer on the phone: one column, the table scrolling inside its frame |
| [`ui/trends_mobile_light.png`](ui/trends_mobile_light.png) | the trends page on the phone, light theme |
| [`ui/trends_projection_desktop_dark.png`](ui/trends_projection_desktop_dark.png) | added after the showcase: the trends page's Following panel with the projection on (keyword `scanner`, 7-day window, 7 days ahead): the boundary at the last question, the dashed projection with its nominal 80% band, the latest and the projected total, the label and the notice that it is illustrative |
| [`ui/trends_projection_mobile_light.png`](ui/trends_projection_mobile_light.png) | the same on a 390 px phone, light theme |

The two projection pictures come from a later local run (vite's dev server and the demo's fake agent, taken again
after the final review on 2026-12-14, about 23:20 UTC); the trends page needs no API, so they show what the
committed page draws.

Checked in the same run at 320, 375, 390 and 430 px and at 1280, 1440, 1536 and 1920 px (desktop windows at
100% zoom), in 37 page states, a long question in the box included: no page is wider than its window (the main
page, the trends page and the trends frame), no console error, no failed request, and the box shows the whole
question. On a desktop window the content is 1240 px wide (1200 px in a 1280 px window) and the question field
960 px; at 1440x900 the headline, the field and the chips are on the first screen; the default Browse areas
section is about 390 px tall. A colour check over the main page and the trends page in both themes found only
neutrals and the accent (the logo, the hero's pixels and the demo dot aside). The browser tests in
[`src/frontend/e2e/layout.spec.js`](../../src/frontend/e2e/layout.spec.js) repeat these checks in CI against the
demo stack (fake LLM).
