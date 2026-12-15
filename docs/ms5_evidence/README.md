# Milestone 5 evidence

Outputs of commands that were actually run, kept as text, and screenshots. Each text file starts with what was
run, at which commit and when. The `gke_*` and `cd_*` text files are from the real cluster in the team's project
([`../deployment.md`](../deployment.md)), of 2026-12-12 unless their table says otherwise. The screenshots of
the final state come first. In [`ui/`](ui/), pictures whose names start with `live_` show the live app,
`replay_` pictures show a saved production answer replayed in the live page ([below](#the-answer-in-the-readme)),
and the others are of a local run ([below](#the-page-for-the-showcase-local-preview)). Captions for the blog and
the video: [`screenshot_index.md`](screenshot_index.md).

**The requirements of Milestone 5, item by item, with their owners, evidence and status:
[`requirements.md`](requirements.md).**

## Screenshots of the final deployment (2026-12-15)

Taken by hand in a desktop browser on 2026-12-15 between about 03:38 and 03:48 UTC, after the final rollout
(`deploy` run 24) and the two documentation commits that followed it. No picture shows an answer of the app.
Times inside the pictures are US Eastern (UTC-5): "Today at 9:37 PM" is 02:37 UTC
on 2026-12-15. Five pictures are cropped: only empty page background and the page's own buttons and icons were
cut, and the full screenshots are in [`original/`](original/) (two of them as the browser saved them, WebP).
Nothing in a picture was edited.

| # | Picture | Commit | Workflow run |
|---|---|---|---|
| 1 | [`github_actions_history.png`](github_actions_history.png): the Actions page, newest runs first | `3c1dafa` and earlier | `tests` [145](https://github.com/KaijieZhang0831/AC215_FOMOsavior/actions/runs/49448294958), [146](https://github.com/KaijieZhang0831/AC215_FOMOsavior/actions/runs/49453187319), [147](https://github.com/KaijieZhang0831/AC215_FOMOsavior/actions/runs/49454330987); `deploy` [23](https://github.com/KaijieZhang0831/AC215_FOMOsavior/actions/runs/49449151075), [24](https://github.com/KaijieZhang0831/AC215_FOMOsavior/actions/runs/49449409666), [25](https://github.com/KaijieZhang0831/AC215_FOMOsavior/actions/runs/49454012359), [26](https://github.com/KaijieZhang0831/AC215_FOMOsavior/actions/runs/49455251267) |
| 2 | [`github_tests_run_147.png`](github_tests_run_147.png): `tests` run 147, 11 of 11 jobs | `3c1dafa` (the code of `a6be493`) | [`tests` 147](https://github.com/KaijieZhang0831/AC215_FOMOsavior/actions/runs/49454330987) |
| 3 | [`github_deploy_run_24.png`](github_deploy_run_24.png): the final rollout, started by hand | `a6be493` (merge of pull request 39) | [`deploy` 24](https://github.com/KaijieZhang0831/AC215_FOMOsavior/actions/runs/49449409666) |
| 4 | [`gke_workloads_console.png`](gke_workloads_console.png): the console's Workloads page | `a6be493` (running since run 24) | |
| 5 | [`ui/live_home_desktop_dark.png`](ui/live_home_desktop_dark.png): the live home page (not cropped) | `a6be493` | |
| 6 | [`ui/live_trends_projection_desktop_dark.png`](ui/live_trends_projection_desktop_dark.png): the live trends page, projection on | `a6be493` | |

**1. Every push tested; every rollout since the freeze started by hand.**

![GitHub Actions, all workflows: tests runs 142 to 147 passed; deploy runs 20, 22, 23, 25 and 26 skipped; deploy runs 21 and 24 run by hand and passed](github_actions_history.png)

The newest 13 of the repository's 172 workflow runs. Since continuous deployment was frozen (2026-12-14 01:52
UTC, `GKE_DEPLOY_ENABLED=false`), each `deploy` run that a finished `tests` run on `main` started was skipped
(the grey crossed circle: runs 20, 22, 23, 25 and 26 here). The two rollouts in the picture were started by
hand: run 21 (`ce23e75`, the agent's fixed queries, 2026-12-14 14:49 UTC) and run 24 (`a6be493`, 2026-12-15
02:45 UTC). The `tests` runs all passed: 142 for the merge of pull request 38 (`ce23e75`), 143 for `f6e0c7a`,
144 for pull request 39 itself, 145 for its merge (`a6be493`), 146 and 147 for the two documentation commits
after it (`f44f75d`, `3c1dafa`).

**2. `tests` run 147: 11 of 11 jobs passed.**

![GitHub Actions, tests run 147 for commit 3c1dafa: success in 6 min 48 s, all eleven jobs green](github_tests_run_147.png)

The push of `3c1dafa` to `main`, success in 6 min 48 s: the seven jobs of `test.yml` and the matrix job `test`
with its four suites (corpus, rag, agent, training), each with its duration (`kubernetes`, the app on a kind
cluster with the browser tests, 6 min 45 s); below, the first rows of the corpus suite's coverage table. The run
number is not in the picture (it is above the part of the page shown); the commit and picture 1 identify the
run. `3c1dafa`
changed only documentation, so this is the code of `a6be493`, whose run 145 gives the counts and coverage in
[`../testing.md`](../testing.md).

**3. `deploy` run 24: the final rollout of `a6be493`.**

![GitHub Actions, deploy run 24: started by hand for a6be493 on main, success in 5 min 37 s, and the job summary with the Deployments, pods, Services, network policies and FOMO_LLM=vertex](github_deploy_run_24.png)

Started by hand (`workflow_dispatch`) on `main` at `a6be493`; success, job `rollout` 5 min 32 s. The repository
variable `GKE_DEPLOY_ENABLED` was `true` from 02:45:29 to 02:45:39 UTC for this run only
([record](gke_final_rollout.txt)). The summary below is what the job wrote at its end: the tests had passed for
`a6be493`; the three Deployments ready with the images tagged `a6be493` (`agent-api` 1/1, `frontend` 2/2,
`rag-api` 1/1); the new pods running without a restart while the previous `agent-api` pod was still shutting
down; the Services, of which only `frontend` is a LoadBalancer, still at 35.237.93.38 and 2 days 18 hours old
(the rollout did not recreate them); the two network policies; `FOMO_LLM=vertex`, the real model, as before.

**4. The console: three Deployments, all OK.**

![Google Cloud console, Kubernetes Engine, Workloads: agent-api 1/1, frontend 2/2 and rag-api 1/1, status OK, namespace fomo, cluster fomo, Autopilot-managed](gke_workloads_console.png)

Kubernetes Engine, Workloads, in the team's project (the picker shows its name, `ac215`; its ID is
`ac215-508704`), system objects filtered out: `agent-api` 1/1, `frontend` 2/2 and `rag-api` 1/1, status OK,
namespace `fomo`, cluster `fomo`, nodes managed by Autopilot. Taken about an hour after run 24, so these are the
pods of picture 3. The picture shows the final state, not a scaling run: the scaling is in the log
[`gke_scale_demo.txt`](gke_scale_demo.txt) (2 -> 4 -> 2, 753 of 753 requests answered).

**5. The live home page.**

![The home page served by the cluster at http://35.237.93.38, dark theme: Escape the hype. Find the signal., the question field, the example chips, 63 tracked areas, 2,433 unique repos, repo metrics through Dec 13, 2026](ui/live_home_desktop_dark.png)

The page the cluster serves at http://35.237.93.38, dark theme, as in the local preview
[`ui/home_desktop_dark.png`](ui/home_desktop_dark.png): 63 tracked areas, 2,433 unique repos in them, repo
metrics through 2026-12-13 (data release `v3-20261213-d8896748`). It shows the page, not an answer.

**6. The live trends page with the projection on.**

![The trends page served by the cluster: Demo data note, keyword scanner followed, projection on for 7 days: 9 questions observed, about 8.9 projected, nominal 80% interval 5 to 13, Stable, and the notice that the forecast is illustrative](ui/live_trends_projection_desktop_dark.png)

Keywords, 7 days; the keyword `scanner` followed, projection on, 7 days ahead: 9 questions in the 7-day window to
2026-12-13 17:11 UTC (12:11 PM in the picture), about 8.9 projected for the window to 2026-12-20, nominal 80%
interval 5 to 13, labelled Stable. The questions are simulated (the "Demo data" note) and the forecast says it is
illustrative; the repository metrics are real. The numbers are those of the local picture
[`ui/trends_projection_desktop_dark.png`](ui/trends_projection_desktop_dark.png): the cluster serves the committed
page, whose sha256 is that of the file in git ([record](gke_final_rollout.txt)). The README shows
[`ui/live_trends_projection_readme_dark.png`](ui/live_trends_projection_readme_dark.png): this picture cut at the
bottom, below the second repository, where the left column is empty (1035 x 892, the pixels unchanged).

## The answer in the README

The README's main picture is a real answer of the deployed app, shown again in the live page from the saved
response. No question was sent to make the picture.

| | |
|---|---|
| Question | Which Python projects have gained the most stars in the past 30 days? |
| Asked | once, on 2026-12-14 at 14:55:37 UTC, on the GKE app (commit `ce23e75`, data release `v3-20261213-d8896748`); HTTP 200 after 8.9 s |
| How it was answered | route `language_ranking`: the agent's fixed query for this kind of question, with no retrieval and no planner call; `gemini-3.8-flash` wrote the text from the rows in one call (8,744 ms); no answer error |
| Saved response | [`saved_answer_python_30d.json`](saved_answer_python_30d.json), **sanitized public evidence**: the body as it was received, except `session_id` (the handle of that conversation on the agent), which reads `"redacted"`. Everything else is byte for byte the original (sha256 `948e91fe3a906380…`, kept outside the repository; this copy: `765ff1d4f09d022a…`) |
| Checked then | the 10 rows matched an independent query on a local copy of the same data release |

**How the pictures were made (2026-12-15).** A headless Chromium loaded the live page by GET (commit `a6be493`,
whose answer and evidence components are the same as those of `ce23e75`). The question was typed into the field
and sent with Enter. The browser's `POST /api/ask` was answered inside the browser with the original body, byte for
byte (the page does not display `session_id`, the one field the published copy changes), so nothing reached the
agent or the model; any other request that was not a GET would have been refused.
"Show SQL" and "Details" were opened, and the page's text was read back and compared with the JSON: the question,
the answer, the 70 cells of the table, the metric definition, the data window, the SQL, the latency and the model
all match. The window was 1,440 px wide at twice the pixel density. At that width the page puts the evidence
beside the answer, and the SQL box shows the first part of each long line, as on any desktop. The pictures are
crops of that screenshot, with nothing else changed; the dark and the light one come from the same run.

- [`ui/replay_answer_desktop_dark.png`](ui/replay_answer_desktop_dark.png) and
  [`ui/replay_answer_desktop_light.png`](ui/replay_answer_desktop_light.png): from the question field to the end
  of the SQL box, as in the README (2544 x 2098)
- [`ui/replay_answer_full_dark.png`](ui/replay_answer_full_dark.png): the whole answer, with the result table, the
  evidence panel, the latency and the time per step (2544 x 2858)

The metric definition, as the page shows it: "Stars gained in the 30 days to 2026-12-13 (repo_trends.stars_30d,
from GitHub star history) by the repos whose GitHub language is Python, among those in the latest ranking of any
area (one row per repo; areas lists the ones it is ranked in): status hot or seed; retained repos are left out
because their 30-day count is from the day they were last hot. Top 10, ties by name; stars_total = latest total
stars; burst = most of the 30-day stars arrived on one day." Metrics data: 2026-03-31 to 2026-12-13. The SQL in
full:

```sql
SELECT t.repo_name,
       max(t.stars_30d) AS stars_30d,
       coalesce(max(r.stars_total), max(t.stars)) AS stars_total,
       bool_or(t.burst) AS burst,
       string_agg(DISTINCT t.area, ', ' ORDER BY t.area) AS areas,
       any_value(t.description) AS description,
       max(t.measured_at) AS measured_at
FROM repo_trends t
LEFT JOIN repos r USING (repo_id)
WHERE t.status IN ('hot', 'seed') AND t.language = 'Python'
GROUP BY t.repo_name
ORDER BY max(t.stars_30d) DESC NULLS LAST, t.repo_name
LIMIT 10
```

## On GKE (2026-12-12, project `ac215-508704`, cluster `fomo`, code of commit `c1bb58f`)

The app answered with the offline fake LLM throughout: no model was called, and what these files show about
answers is that the path works, not how good a real model's answers are. The address in them is the cluster's
load balancer, which became the showcase's public address (the QR code leads to it; see
[`requirements.md`](requirements.md#the-final-state)).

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
| [`pipeline_rehearsal.txt`](pipeline_rehearsal.txt) | `python -m training pipeline compile`, `python -m training build`, `python -m training.retrain decide --exit-zero` | the ML pipeline as one DAG (build data, tune, three evaluations, the promotion gate), its first step run offline and the gate run on the reports of run 1 (decision: keep); no model call, no cloud |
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
screenshots of the cluster. Two of the same views as the cluster serves them are pictures 5 and 6
[above](#screenshots-of-the-final-deployment-2026-12-15).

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
