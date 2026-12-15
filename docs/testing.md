# Tests and coverage (Milestone 5)

What is tested, how much of the code the tests run, and what they do not run. Measured on 2026-12-12 on a
Windows laptop with Python 3.14: the four service suites (their code is still that of `c8ffac3`) and the
frontend suite (Node 22) at commit `aa899f8`, which merges the latest change of the React page (`7119f73`)
with the deployment work; the infrastructure suite at `9512e1c`, and that suite also in a Linux container
with Python 3.12, as CI runs it. CI measures the same thing on every pull request and fails a suite under 70%
([`.github/workflows/test.yml`](../.github/workflows/test.yml)); its run 111, on GitHub's Linux runners with
Python 3.14, reported the same counts and percentages for the four service suites and the frontend.

The `src/agent` and `src/rag` rows and their tables below were measured again on 2026-12-12, on Linux with
Python 3.12 and with no credentials on the machine, after two changes to those packages: the stop after a
403 in the serving path (pull request 30) and the review of the indexed content (`rag audit`, and the content
filter on the sources of a response). The `src/agent` row was measured once more on 2026-12-13, in the same
way, after the content filter was put on the result table that `POST /ask` returns (three tests added). The
other suites' code did not change.

The `src/training` and `src/frontend` rows were measured again on 2026-12-14 (Windows, Python 3.14, Node 22) on
the branch that adds the projection of question counts to the trends page (`training/forecast.py`, 70 tests). The
training row also covers the demand report, the area summaries and the retraining record, which were added to
the package after 2026-12-12.

**The final `main`.** CI run 145 (GitHub's Linux runners, Python 3.14) tested commit `a6be493` on 2026-12-15 and
passed all eleven jobs: `src/agent` 471 tests passed and 8 skipped, 96.50% of its statements; `src/training` 186,
95.07%; `src/rag` 85, 96.69%; `src/corpus` 95.23%; `infra` 201, 100%; 82 Vitest tests; and the 45 browser
tests, in job `e2e` against the demo stack and in job `kubernetes` against a kind cluster. Runs 146 to 148
tested the three documentation commits after it (`f44f75d`, `3c1dafa` and `df48b32`, the same code) and passed all
eleven jobs too ([run 147](ms5_evidence/github_tests_run_147.png), [the Actions page](ms5_evidence/github_actions_history.png)).
The Results table below gives the numbers of
[run 148](https://github.com/KaijieZhang0831/AC215_FOMOsavior/actions/runs/49460288625), read from its job logs.
For `src/agent` and `src/corpus` they replace older numbers measured on a laptop before the agent's fixed queries
(pull request 38) and a change to the corpus code on 2026-12-14; those numbers are kept under the table, with the
tables of unrun lines that belong to them.

## How it was measured

```bash
cd src/agent && uv run --locked pytest -q tests --cov=agent --cov-report=term-missing --cov-fail-under=70
# the same in src/corpus (--cov=corpus), src/rag (--cov=rag), src/training (--group pipeline, --cov=training)
cd infra && uv run --locked pytest -q tests --cov=fomo_infra --cov-report=term-missing --cov-fail-under=70
cd src/frontend && npm test
```

The coverage scope is each service's own package (`--cov=<package>`), unchanged since Milestone 3; nothing
was excluded to raise a number. For this measurement every suite also ran with `FOMO_LLM=fake`, with
Google's credentials path pointing at a file that does not exist, and with a pytest plugin that refuses and
counts every connection that leaves the machine. **The count was 0 in all five suites**: no test reached a
model, a cloud project or any other host.

## Results

CI run 148 (2026-12-15, commit `df48b32`, the code of the final deployment; GitHub's Linux runners, Python 3.14).
The measurements described at the top of this page gave the same numbers for `src/rag`, `src/training`, `infra`
and `src/frontend`.

| Suite | What it is | Tests | Line coverage | Gate |
|---|---|---|---|---|
| [`src/agent`](../src/agent/tests/) | the API and backend: FastAPI app, workflow, SQL guard, retrieval clients, request limits, benchmark runner, fixed queries | 471 passed, 8 skipped | **96.50%** of 2,398 statements | 70% |
| [`src/rag`](../src/rag/tests/) | the retrieval service: chunking, index, API, index download and publication, the review of the indexed content | 85 | **96.69%** of 605 | 70% |
| [`src/corpus`](../src/corpus/tests/) | data collection and processing | 62 | **95.23%** of 1,781 | 70% |
| [`src/training`](../src/training/tests/) | tuning data, split, tuning job driver, evaluation wrapper, promotion gate, pipeline definition, demand report and trends page, projection of question counts | 186 | **95.07%** of 1,827 | 70% |
| [`infra`](../infra/tests/) | the Pulumi program (27), the rendered Kubernetes manifests (61), `scripts/deploy_gke.sh` and the helpers it shares with the local script against stand-ins (96), the two workflows read as data and the deploy workflow's two gates run as a runner runs them (17) | 201 | **100%** of 87 (the Pulumi program) | 70% |
| [`src/frontend`](../src/frontend/src/test/) | React components and the API client (Vitest) | 82 | not measured (the course's threshold is for the API and backend) | none |

The `src/corpus` count is the number of passed tests in the job's progress line (with `-q` it printed no summary
line). Earlier measurements, kept for the record: `src/agent` 373 tests, **96.17%** of 1,984 statements
(2026-12-13, Linux, Python 3.12, before the fixed queries); `src/corpus` 57 tests, **95.15%** of 1,754 (2026-12-12,
Windows, Python 3.14, before the corpus change of 2026-12-14).

Beyond the suites, against running software:

| Check | Runs against | Result |
|---|---|---|
| Browser tests, [`src/frontend/e2e`](../src/frontend/e2e/) (Playwright; 6 tests on 2026-12-12, 45 now) | the app on the local Kubernetes cluster | 6 passed on 2026-12-12 ([output](ms5_evidence/local_playwright.txt)); all 45 in CI runs 145 to 148, against the demo stack and on a kind cluster |
| `scripts/k8s_local.sh test` | the local Kubernetes cluster | 28 of 28 ([output](ms5_evidence/local_test.txt)) |
| `scripts/k8s_local.sh scale-demo` | the same | 300 of 300 requests answered during 1 -> 3 -> 1 ([output](ms5_evidence/local_scale_demo.txt)) |
| `scripts/k8s_local.sh failures` | the same | 10 of 10; 271 of 271 requests answered while `agent-api` was replaced ([output](ms5_evidence/local_failures.txt)) |
| `scripts/k8s_local.sh limits` | the same | 6 of 6; the question over 30 in a minute got 429 ([output](ms5_evidence/local_limits.txt)) |
| `pulumi preview` of [`infra/`](../infra/) | the real provider, with the network closed | 22 to create, no error ([output](ms5_evidence/pulumi_preview_offline.txt)) |
| `scripts/deploy_gke.sh check` | the project, read-only | nothing stands in the way ([output](ms5_evidence/gke_check_readonly.txt)) |
| `scripts/deploy_gke.sh plan` | the project, read-only: `check`, then `pulumi preview` with the project's credentials against an empty state on the laptop | 22 to create, no error; the images and Kubernetes objects it would add ([output](ms5_evidence/gke_plan_readonly.txt)) |
| `scripts/deploy_gke.sh deploy` | **the project, for real** (2026-12-12, commit `c1bb58f`) | 22 resources created, three images built, three Deployments ready, 9 of 9 checks of the deployment, 139,307 of 139,307 chunks served ([output](ms5_evidence/gke_deploy.txt)) |
| `scripts/deploy_gke.sh verify`, then by hand: the proxy's routes, one question, the request limit | the GKE cluster, through its load balancer, with the fake LLM | 9 of 9 again; every route answers as the proxy is written; 10 questions accepted in a minute and the 11th refused with 429 ([output](ms5_evidence/gke_verify.txt)) |
| by hand: who reaches whom, which identity each pod has, what its accounts may do | the GKE cluster and the project's IAM | the two network policies hold; `agent-api` and `rag-api` have their own Google identities and no role on Vertex AI; no pod holds a key or a token ([output](ms5_evidence/gke_safety.txt)) |
| `scripts/deploy_gke.sh scale-demo` | the GKE cluster | 753 of 753 requests answered during 2 -> 4 -> 2 ([output](ms5_evidence/gke_scale_demo.txt)) |
| The deploy workflow, started by a push: `tests` run 115 then `deploy` run 5 (commit `54d2376`); `tests` run 116 then `deploy` run 7 (commit `bf2cd05`); `tests` run 117 then `deploy` run 8 (commit `40ea66a`) | **GitHub Actions and the GKE cluster, for real** (2026-12-12) | all three rolled out: sign-in without a key, three images built and pushed, rolling update, 11 of 11 checks, 4 min 7 s, 4 min 8 s and 4 min 48 s ([first](ms5_evidence/cd_first_run.txt), [second](ms5_evidence/cd_second_run.txt), [third](ms5_evidence/cd_third_run.txt)) |
| by hand, after each of the first two: the images of the Deployments and of the pods against the repository; the address; the model setting; the data; the project's resources before and after | the GKE cluster and the project | the pods run the digests the jobs pushed (3 of 3, twice); the address and `FOMO_LLM=fake` unchanged; 139,307 of 139,307 chunks; nothing in the project changed but the images added ([output](ms5_evidence/cd_cluster.txt), [project](ms5_evidence/cd_exposure.txt)) |
| by hand, after the third: the images of the pods against the repository and against the job's log; the address; the model setting | the GKE cluster | 3 of 3 digests the same in all three places; the address and `FOMO_LLM=fake` unchanged ([output](ms5_evidence/cd_third_run.txt)) |
| a laptop outside the cluster asking `/healthz` and `/api/health` about every 1.4 s during the first two automatic rollouts, until 51 and 41 seconds after the rolling updates | the load balancer's address | 355 of 355 and 469 of 469 answered with 200; 58 and 59 of them during the rolling updates themselves ([output](ms5_evidence/cd_cluster.txt)). The third rollout and the half hour after each were not watched from outside |
| read afterwards from Cloud Logging and from the cluster's events: what the autoscaler did to the app's pods on 2026-12-12 | the GKE cluster | seven times a frontend pod and three times the `agent-api` pod deleted for a node scale-down; the three within 24 minutes of the third rolling update; 25 seconds from the third deletion to a ready pod. What a visitor would have got then was not measured ([output](ms5_evidence/cd_third_run.txt); [`deployment.md`](deployment.md#10-what-was-tested-where)) |
| by hand: an eviction request for the only `agent-api` pod and for the only `rag-api` pod, with the disruption budgets applied; then every check of the CI job `kubernetes` | the local Kubernetes cluster | both evictions refused (429), a dry-run eviction of the frontend pod accepted, the same pods afterwards; 28 of 28, 6 browser tests, 492 of 492 requests during scaling, 10 of 10 and 6 of 6 with the budgets in place ([output](ms5_evidence/local_budgets.txt)). Not run on GKE |
| The guards of the deploy workflow: run 4 (an older commit of `main`) run again; run 6 started by hand | GitHub Actions and the cluster | the old run rolled out nothing (every step after the guard skipped, 7 s); the run by hand found the passed `tests` run, built nothing and changed nothing, 11 of 11 checks ([output](ms5_evidence/cd_guards.txt)) |
| by hand, on the version the workflow rolled out: the proxy's routes, the request limit, what answers from outside | the load balancer and the nodes' addresses | routes as written; 10 questions accepted in a minute and the 11th refused with 429; only port 80 of the load balancer answers ([output](ms5_evidence/cd_exposure.txt)) |

The five outputs from the local cluster were recorded at commit `bdde33f`, before the page's latest change
and before the scripts learned to wait for the Services (below). The same five checks passed again with the
code of `dee35fa` and the page rebuilt: 28 of 28, 6 browser tests, 374 of 374 requests answered during
scaling, 10 of 10 and 6 of 6. The browser tests and the retrieval check on docker compose (jobs `e2e` and
`e2e-retrieval`) run in CI and were not run again for this page.

**Do the infrastructure tests notice a broken rule?** They were checked by breaking 41 rules one at a time
(Vertex AI access granted by default, two `agent-api` replicas, `FOMO_LLM=vertex` in the GKE overlay, a route
to the rest of the API, an open network policy, the deployment confirmation removed, the project check
removed, a question asked while a real model is on, and so on) and running the tests each time. 39 were
caught at once. The other two showed gaps (the service accounts' own token setting, and the load helper's
refusal of paths that could cost a model call); a test was added for each, and all 41 are caught now.
The disruption budgets came later and were checked the same way: six changes (a selector that matches no
pod, one that matches the frontend's pods, 0 instead of 1, the file left out of the base, a second
`agent-api` replica, the old API version), and each made a test fail.

**And what the tests did not notice.** Before the first push the whole change was reviewed once more, by a
reviewer that had not written it. It found nine faults that every test above had passed over, because each
needs a situation the stand-ins did not have: a commit deployed to Cloud Run and to GKE (the cluster would
have served the Cloud Run page), `llm fake` leaving the old pod in service while the new one starts, a
`tests` run finishing late (an older commit rolled out over a newer one), a second deployment within 30 days
of a `destroy` (the identity pool's id is still taken), a login that ran out during `destroy` or `plan`, a
`PULUMI_BACKEND_URL` of one's own in the shell, a load loop that outlives its script, and a frontend pod
that stops before the cloud load balancer has let go of it. Each is fixed in a commit of its own, with tests
that set up exactly that situation; `git log` has the reasons. One of the new tests was itself checked by
taking its fix out again, and it failed as it should. The lesson for reading the numbers on this page: 100%
of 87 statements says the Pulumi program is run by its tests, not that the deployment is right.

**And what the first run on GitHub found.** Run 111 of the workflow, the first after the push of 2026-12-12,
passed ten of its eleven jobs and failed `kubernetes` at one of the 28 checks of `scripts/k8s_local.sh test`:
the first question had no retrieved chunks. `kubectl rollout status` returns when the pods are ready, and the
cluster sends a Service's traffic to a new pod a moment later. On the runner the question was asked in that
moment, and `agent-api`'s connection to `rag-api` was refused. No run on the laptop had shown it. Measured
afterwards in a Linux container with the runner's versions of kind and Kubernetes, four times out of four:
the Service answered 0.6 to 1.1 s after the rollout was reported, and a question asked at once had a
retrieval error. The scripts now wait until the app answers through its Services before they check anything
(`cb712aa`; the same wait in the GKE verification, `dee35fa`). The first version of that fix passed on Linux
and failed on Windows, where Git Bash hands `curl -o /dev/null` a path that a Windows program cannot open;
one test now runs the helper with the real curl. Each of the two faults was invisible on one of the two
systems, which is the reason the job runs on GitHub and not only on a laptop. Run 112, on the fixed scripts
(commit `a702b42`), passed all eleven jobs; in `kubernetes`: 28 of 28 checks, 6 browser tests, 2,996 of 2,996
requests answered during scaling, the failure drills 10 of 10 and the request limits 6 of 6.

**And what continuous deployment found.** Reading the workflow against what it promises, before it was
switched on, showed two gaps that no test had. Started by hand, the job rolled out the head of `main`
whatever its tests had said, because only the automatic way in had a `tests` run in front of it; it now asks
GitHub for a passed run of that commit first (`eff014f`). And the checks a rollout ends with never looked at
the second hop of a question, from `agent-api` to `rag-api`: with that hop cut, every pod is ready, `rag-api`
reports its whole index from inside its own pod, and the one fake-LLM question is still answered, because
retrieval falls back to keyword search. `verify` now checks the hop and reads the question's trace
(`54d2376`). Both were checked by taking the fix out again: 11 of 11 such changes made a test fail.

Then the first automatic rollout (run 5) worked, and its log had one line that should not have been there:
"there are uncommitted changes", on a fresh clone. The sign-in step puts a file into the checkout. The note
was harmless there, and it pointed at a real fault: `deploy` refuses a checkout with uncommitted changes and
`rollout` did not, although a tag that exists is never built again, so one image built from somebody's local
changes would be what every later rollout of that commit runs. `rollout` now refuses too, no image is built
for a tag that is not the commit checked out, and git ignores the sign-in file (`bf2cd05`; 6 of 6 changes
that take a part of it out make a test fail); run 7 is that commit rolling itself out, without the line. As with run 111, the fault needed the real thing to show: no
stand-in had a sign-in step that writes into the checkout.

## What the tests do not run

### Lines inside the measured packages

Every module that is not fully covered, and the functions its unrun lines belong to (the number is how many
lines of that function no test runs). Produced from the coverage reports of the measurements described at the top
of this page; for `src/agent` and `src/corpus` these are the earlier measurements kept under the Results table (CI
reports coverage per file, not per function: run 148's per-file numbers are in its job logs).

**`src/agent` (76 of 1,984 statements not run; measured 2026-12-13, before the fixed queries)**

| Module | Statements | Not run | Coverage | Where |
|---|---|---|---|---|
| `agent/__main__.py` | 163 | 22 | 87% | `cmd_retrieval_eval()` (23): the `agent retrieval-eval` command line, which compares retrievers on a benchmark file. Its building blocks in `retrieval_eval.py` are tested; the command that wires them is not |
| `agent/evaluate.py` | 299 | 17 | 94% | `main()` (7), `score()` (5), `_norm()` (2), `index()` (1), `fill_expected()` (1), `print_report()` (1): branches of the benchmark runner's command line and of result comparison |
| `agent/workflow.py` | 151 | 6 | 96% | `_fmt()` (3), `fallback_answer()` (2), `run()` (1): number formatting cases and one branch of the written-out answer |
| `agent/fetch_data.py` | 42 | 5 | 88% | `fetch()` (5): the branch where an optional file (`hot.json`) is missing in the bucket. The real Cloud Storage client is never called in tests (a stand-in reader is) |
| `agent/retrieval.py` | 280 | 5 | 98% | `get_retriever()` (3), `retrieve()` (1), `_post()` (1): the in-process `rag` retriever's branch and the error messages for a missing `FOMO_RETRIEVER_URL` and an unknown retriever name |
| `agent/contracts.py` | 59 | 4 | 93% | `jsonable()` (4): conversions of rarely returned SQL types |
| 12 more modules | | 1 or 2 each | 95% to 99% | single branches: `answer()` in `baseline.py`, `run_compare()` in `compare.py`, `build_fake_db()` in `fakes.py`, `forwarded_hops()` in `ratelimit.py` (a value that is not a number), `judge()` and `summarize()` in `rubric.py`, and one line each in `budget.py`, `content_filter.py`, `llm.py`, `logs.py`, `prompts.py`, `schema_context.py`, `sqlguard.py` |

**`src/rag` (20 of 605)**

| Module | Statements | Not run | Coverage | Where |
|---|---|---|---|---|
| `rag/publish_index.py` | 78 | 8 | 90% | `gcs_upload()` (5), `gcs_download()` (4), `check_store()` (1): the two functions that talk to Cloud Storage. Tests pass stand-ins for them, so the real upload and download are never run |
| `rag/__main__.py` | 67 | 7 | 90% | `main()` (7): the `publish-index` branch of the command line |
| `rag/audit.py` | 117 | 2 | 98% | `unpack_archive()` (2): copying a local archive where a link to it cannot be made. The download of an archive from Cloud Storage is the function `rag serve` uses; the test passes a stand-in for it |
| `rag/chunker.py`, `rag/index.py`, `rag/logs.py` | | 1 each | 96% to 98% | single branches |

**`src/corpus` (85 of 1,754; measured 2026-12-12, before the corpus change of 2026-12-14)**

| Module | Statements | Not run | Coverage | Where |
|---|---|---|---|---|
| `corpus/client.py` | 149 | 16 | 89% | `get()` (10), `graphql()` (3), `load_token()` (2), `rate_limit()` (1): retry and rate-limit branches of the GitHub client; GitHub is never called in tests |
| `corpus/__main__.py` | 352 | 15 | 96% | `setup_logging()` (14): the log file set-up of the command line |
| `corpus/sources/repo.py` | 68 | 7 | 90% | `_refresh_chunk()` (7) |
| `corpus/stages.py` | 65 | 7 | 89% | `reclean()` (3), `validate_current()` (3), `process()` (1) |
| `corpus/versioning.py` | 71 | 7 | 90% | `pin_with_dvc()` (7): calling `dvc` and `git` to pin a data version |
| `corpus/api.py` | 53 | 6 | 89% | `docs()` (5), `version()` (1), `hot()` (1) |
| 11 more modules | | 1 to 4 each | 92% to 99% | `preflight()` in `checks.py`, `_consistent()` in `contract.py`, `selftest()`, `compute()` in `metrics.py`, and single lines elsewhere |

**`src/training` (90 of 1,827)**

| Module | Statements | Not run | Coverage | Where |
|---|---|---|---|---|
| `training/tune.py` | 405 | 39 | 90% | `main()` (21), `poll()` (7), `sync()` (4) and five more: the command line of a tuning run and branches of waiting for a Vertex AI tuning job. No test starts a tuning job; the job's replies are stand-ins |
| `training/build_sft.py` | 189 | 21 | 89% | `build()` (17), `check()` (3), `example()` (1), `answer_examples()` (1): branches of building the tuning files |
| `training/forecast.py` | 315 | 9 | 97% | the error raised for a non-finite forecast (no method gives one), the backtest table's lines for a log with no cases or no chosen method, and the `__main__` line |
| `training/demand.py` | 355 | 7 | 98% | single branches for malformed log entries, a repo name the leader lists skip, and the `__main__` line |
| `training/credentials.py` | 8 | 3 | 62% | `load_wandb_key()` (3): reading the W&B key from Secret Manager, which tests never contact |
| `training/domains.py`, `retrain.py`, `evaluate.py`, `gate.py`, `__main__.py`, `split.py` | | 1 to 3 each | 95% to 99% | command-line branches and a snapshot without export metadata |

**`infra`**: the Pulumi program is fully covered.

### Code outside the measured packages

Not part of any coverage number, and with no test that runs it:

| Code | What it is | Tested how, if at all |
|---|---|---|
| `scripts/deploy_cloudrun.sh`, `scripts/deploy_rag.sh`, `scripts/run_pipeline.sh`, `scripts/setup_monitoring.sh`, `scripts/bucket_sync.sh` | deployment, pipeline and data scripts of Milestones 2 to 4 that act on the cloud project | not run by any test; two tests read `setup_monitoring.sh` and `deploy_cloudrun.sh` as text. They were run by hand in their milestones |
| `scripts/corpus_*.sh`, `scripts/snapshot.sh` | data collection helpers | not run by tests (one test checks how `run_all.sh` calls `snapshot.sh`) |
| `scripts/k8s_local.sh`, `scripts/e2e_local.sh` | checks that need Docker | each is a CI job of its own; no unit test |
| `scripts/deploy_gke.sh` | the GKE deployment | 96 tests against stand-ins (eight of them for the helpers of `scripts/k8s_checks.sh`). Run against the project for real on 2026-12-12: `check`, `plan`, `deploy`, `verify` and `scale-demo` by hand, and `rollout` four times by the deploy workflow, three of them started by a push ([evidence](ms5_evidence/)); by 2026-12-15 the deploy workflow had rolled out eleven commits there (eight after a push, three started by hand), and `llm` had run there twice (2026-12-14). Only ever run with stand-in tools: `restart`, `destroy`, and the undoing of a rollout that does not finish |
| `.github/workflows/deploy.yml` | continuous deployment | linted; its rules are checked by 17 tests that read both workflows as data, and its two gates (is this the newest commit, did the tests pass) are run with bash against a throw-away repository and a stand-in for GitHub's CLI. On GitHub by 10:36 UTC on 2026-12-12: three runs started by a push that rolled their commits out, one started by hand that found nothing to change, and one for an older commit that had to roll out nothing; by 2026-12-15, eleven rollouts and, since the freeze of 2026-12-14, eight runs skipped by the switch. Never seen there: a run refused because the tests had not passed, and a failing rollout |
| `src/corpus/dashboard/app.py` | the Streamlit data dashboard | none |
| `src/rag/scripts/`, `benchmark/audit/`, `benchmark/build_qa_pairs.py`, `benchmark/evaluation/analyze_eval.py` | one-off analysis and benchmark-building scripts | none that run them |
| `src/frontend` | the React page | 82 Vitest tests and 45 browser tests (Playwright; 9 in `e2e/app.spec.js`, 22 in `e2e/layout.spec.js`, 14 in `e2e/projection.spec.js`: user flows, phone and desktop widths, first screens, areas by keyboard and search, the trends page's views and colours, theme, logo, waiting state and, with reduced motion, nothing moving in it, one data release on both pages; since 2026-12-14 the trends page's projection: off by default, observed against projected, hover and time travel, keywords and areas, keyboard, both themes from 320 to 1440 px). On 2026-12-14 all 45 passed in one run against vite and the fake agent, and the 36 tests of the layout and projection files passed three times each (`--repeat-each=3`: 108 runs); line coverage is not measured |

### What no test here can show

- **Real services.** Cloud Storage, Vertex AI, Secret Manager, GitHub and W&B are replaced by stand-ins in
  every test. That the real ones accept our requests is shown only by the runs of earlier milestones and, for
  the new deployment, by the deployment to GKE of 2026-12-12: Cloud Storage, Artifact Registry, Cloud Build
  and GKE itself. Vertex AI was not part of it; it serves that app since 2026-12-13, which no test checks.
- **The model's answers.** Every test uses the offline fake LLM or an injected function. Answer quality is the
  subject of the benchmark evaluations of Milestones 3 and 4 (`benchmark/evaluation/`), which were not run
  again.
- **GKE, beyond one day.** Autopilot's scheduling, Workload Identity, the downloads from the bucket and
  the cloud load balancer were seen to work on 2026-12-12: once by hand, then in four runs of `rollout` by
  the deploy workflow, whose last step runs the same checks against the cluster after every rollout (eleven
  rollouts by 2026-12-15). A rollout that fails, the way back from it and the tear-down are untested there;
  the model switch ran there by hand on 2026-12-14. No check here looks at what the cluster does on its own
  between rollouts: on 2026-12-12 its autoscaler deleted the one `agent-api` pod three times. The disruption
  budgets added afterwards held for the eight hours and two rollouts they were watched
  ([`deployment.md`](deployment.md#10-what-was-tested-where)); one day is all that says.
