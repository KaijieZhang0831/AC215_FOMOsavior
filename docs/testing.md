# Tests and coverage (Milestone 5)

What is tested, how much of the code the tests run, and what they do not run. Measured on 2026-12-12 on a
Windows laptop with Python 3.14: the four service suites (their code is still that of `c8ffac3`) and the
frontend suite (Node 22) at commit `aa899f8`, which merges the latest change of the React page (`7119f73`)
with the deployment work; the infrastructure suite at `dee35fa`, and that suite also in a Linux container
with Python 3.12, as CI runs it. CI measures the same thing on every pull request and fails a suite under 70%
([`.github/workflows/test.yml`](../.github/workflows/test.yml)); its run 111, on GitHub's Linux runners with
Python 3.14, reported the same counts and percentages for the four service suites and the frontend.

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

| Suite | What it is | Tests | Line coverage | Gate |
|---|---|---|---|---|
| [`src/agent`](../src/agent/tests/) | the API and backend: FastAPI app, workflow, SQL guard, retrieval clients, request limits, benchmark runner | 358 | **96.12%** of 1,959 statements | 70% |
| [`src/rag`](../src/rag/tests/) | the retrieval service: chunking, index, API, index download and publication | 74 | **96.18%** of 471 | 70% |
| [`src/corpus`](../src/corpus/tests/) | data collection and processing | 57 | **95.15%** of 1,754 | 70% |
| [`src/training`](../src/training/tests/) | tuning data, split, tuning job driver, evaluation wrapper, promotion gate, pipeline definition | 57 | **93.11%** of 1,001 | 70% |
| [`infra`](../infra/tests/) | the Pulumi program (27), the rendered Kubernetes manifests (57), `scripts/deploy_gke.sh` and the helpers it shares with the local script against stand-ins (91), the two workflows read as data (8) | 183 | **100%** of 87 (the Pulumi program) | 70% |
| [`src/frontend`](../src/frontend/src/test/) | React components and the API client (Vitest) | 28 | not measured (the course's threshold is for the API and backend) | none |

Beyond the suites, against running software:

| Check | Runs against | Result |
|---|---|---|
| Browser tests, [`src/frontend/e2e`](../src/frontend/e2e/) (Playwright, 6 tests) | the app on the local Kubernetes cluster | 6 passed ([output](ms5_evidence/local_playwright.txt)) |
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

## What the tests do not run

### Lines inside the measured packages

Every module that is not fully covered, and the functions its unrun lines belong to (the number is how many
lines of that function no test runs). Produced from the coverage reports of the run above.

**`src/agent` (76 of 1,959 statements not run)**

| Module | Statements | Not run | Coverage | Where |
|---|---|---|---|---|
| `agent/__main__.py` | 163 | 22 | 87% | `cmd_retrieval_eval()` (23): the `agent retrieval-eval` command line, which compares retrievers on a benchmark file. Its building blocks in `retrieval_eval.py` are tested; the command that wires them is not |
| `agent/evaluate.py` | 299 | 17 | 94% | `main()` (7), `score()` (5), `_norm()` (2), `index()` (1), `fill_expected()` (1), `print_report()` (1): branches of the benchmark runner's command line and of result comparison |
| `agent/workflow.py` | 149 | 6 | 96% | `_fmt()` (3), `fallback_answer()` (2), `run()` (1): number formatting cases and one branch of the written-out answer |
| `agent/fetch_data.py` | 42 | 5 | 88% | `fetch()` (5): the branch where an optional file (`hot.json`) is missing in the bucket. The real Cloud Storage client is never called in tests (a stand-in reader is) |
| `agent/retrieval.py` | 280 | 5 | 98% | `get_retriever()` (3), `retrieve()` (1), `_post()` (1): the in-process `rag` retriever's branch and the error messages for a missing `FOMO_RETRIEVER_URL` and an unknown retriever name |
| `agent/contracts.py` | 59 | 4 | 93% | `jsonable()` (4): conversions of rarely returned SQL types |
| 12 more modules | | 1 or 2 each | 95% to 99% | single branches: `answer()` in `baseline.py`, `run_compare()` in `compare.py`, `build_fake_db()` in `fakes.py`, `forwarded_hops()` in `ratelimit.py` (a value that is not a number), `judge()` and `summarize()` in `rubric.py`, and one line each in `budget.py`, `content_filter.py`, `llm.py`, `logs.py`, `prompts.py`, `schema_context.py`, `sqlguard.py` |

**`src/rag` (18 of 471)**

| Module | Statements | Not run | Coverage | Where |
|---|---|---|---|---|
| `rag/publish_index.py` | 78 | 8 | 90% | `gcs_upload()` (5), `gcs_download()` (4), `check_store()` (1): the two functions that talk to Cloud Storage. Tests pass stand-ins for them, so the real upload and download are never run |
| `rag/__main__.py` | 58 | 7 | 88% | `main()` (7): the `publish-index` branch of the command line |
| `rag/chunker.py`, `rag/index.py`, `rag/logs.py` | | 1 each | 96% to 98% | single branches |

**`src/corpus` (85 of 1,754)**

| Module | Statements | Not run | Coverage | Where |
|---|---|---|---|---|
| `corpus/client.py` | 149 | 16 | 89% | `get()` (10), `graphql()` (3), `load_token()` (2), `rate_limit()` (1): retry and rate-limit branches of the GitHub client; GitHub is never called in tests |
| `corpus/__main__.py` | 352 | 15 | 96% | `setup_logging()` (14): the log file set-up of the command line |
| `corpus/sources/repo.py` | 68 | 7 | 90% | `_refresh_chunk()` (7) |
| `corpus/stages.py` | 65 | 7 | 89% | `reclean()` (3), `validate_current()` (3), `process()` (1) |
| `corpus/versioning.py` | 71 | 7 | 90% | `pin_with_dvc()` (7): calling `dvc` and `git` to pin a data version |
| `corpus/api.py` | 53 | 6 | 89% | `docs()` (5), `version()` (1), `hot()` (1) |
| 11 more modules | | 1 to 4 each | 92% to 99% | `preflight()` in `checks.py`, `_consistent()` in `contract.py`, `selftest()`, `compute()` in `metrics.py`, and single lines elsewhere |

**`src/training` (69 of 1,001)**

| Module | Statements | Not run | Coverage | Where |
|---|---|---|---|---|
| `training/tune.py` | 405 | 39 | 90% | `main()` (21), `poll()` (7), `sync()` (4) and five more: the command line of a tuning run and branches of waiting for a Vertex AI tuning job. No test starts a tuning job; the job's replies are stand-ins |
| `training/build_sft.py` | 189 | 21 | 89% | `build()` (17), `check()` (3), `example()` (1), `answer_examples()` (1): branches of building the tuning files |
| `training/credentials.py` | 8 | 3 | 62% | `load_wandb_key()` (3): reading the W&B key from Secret Manager, which tests never contact |
| `training/evaluate.py`, `gate.py`, `__main__.py`, `split.py` | | 1 or 2 each | 95% to 99% | command-line branches |

**`infra`**: the Pulumi program is fully covered.

### Code outside the measured packages

Not part of any coverage number, and with no test that runs it:

| Code | What it is | Tested how, if at all |
|---|---|---|
| `scripts/deploy_cloudrun.sh`, `scripts/deploy_rag.sh`, `scripts/run_pipeline.sh`, `scripts/setup_monitoring.sh`, `scripts/bucket_sync.sh` | deployment, pipeline and data scripts of Milestones 2 to 4 that act on the cloud project | not run by any test; two tests read `setup_monitoring.sh` and `deploy_cloudrun.sh` as text. They were run by hand in their milestones |
| `scripts/corpus_*.sh`, `scripts/snapshot.sh` | data collection helpers | not run by tests (one test checks how `run_all.sh` calls `snapshot.sh`) |
| `scripts/k8s_local.sh`, `scripts/e2e_local.sh` | checks that need Docker | each is a CI job of its own; no unit test |
| `scripts/deploy_gke.sh` | the GKE deployment | 91 tests against stand-ins (eight of them for the helpers of `scripts/k8s_checks.sh`). Run against the project for real on 2026-12-12: `check`, `plan`, `deploy`, `verify` and `scale-demo`, each once or twice ([evidence](ms5_evidence/)). Only ever run with stand-in tools: `rollout`, `llm`, `restart` and `destroy` |
| `.github/workflows/deploy.yml` | continuous deployment | linted, and its rules are checked by 8 tests that read both workflows as data. On GitHub its one job has only been skipped (the switch is off), so no step of it has ever run |
| `src/corpus/dashboard/app.py` | the Streamlit data dashboard | none |
| `src/rag/scripts/`, `benchmark/audit/`, `benchmark/build_qa_pairs.py`, `benchmark/evaluation/analyze_eval.py` | one-off analysis and benchmark-building scripts | none that run them |
| `src/frontend` | the React page | 28 Vitest tests and 6 browser tests; line coverage is not measured |

### What no test here can show

- **Real services.** Cloud Storage, Vertex AI, Secret Manager, GitHub and W&B are replaced by stand-ins in
  every test. That the real ones accept our requests is shown only by the runs of earlier milestones and, for
  the new deployment, by the deployment to GKE of 2026-12-12: Cloud Storage, Artifact Registry, Cloud Build
  and GKE itself. Vertex AI was not part of it.
- **The model's answers.** Every test uses the offline fake LLM or an injected function. Answer quality is the
  subject of the benchmark evaluations of Milestones 3 and 4 (`benchmark/evaluation/`), which were not run
  again.
- **GKE, beyond one deployment.** Autopilot's scheduling, Workload Identity, the downloads from the bucket and
  the cloud load balancer were seen to work once, on 2026-12-12, by hand. No automated test runs against the
  cluster; a second deployment over the first (`rollout`), the model switch and the tear-down are untested
  there.
