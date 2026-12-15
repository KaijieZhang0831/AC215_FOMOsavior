# Milestone 5: requirements and evidence

What the course's [Milestone 5 page](https://harvard-iacs.github.io/2026-AC215/milestone5/) asks for, where each
item is built, what shows that it works, and what is left. This page was part of the top-level README until
2026-12-15. It moved here word for word except for its links and for items 8 to 10, 12 and 15 to 17, which were
updated that day (8 to 10 and 12 when the ML pipeline gained its promotion gate step, pull request 41). The owners
are as the team recorded them: Zun is Zun Cao, Monica is Monica Liu, Nick is Zihan Su, Ivy is
Yixuan Xin, and Jacky is Kaijie Zhang. The product overview is the [README](../../README.md); every evidence file
is listed in [the evidence index](README.md).

## The final state

Milestone 4 left one application that starts with one command on a laptop and is deployed to Cloud Run by
hand. Milestone 5 puts the same three images on Kubernetes, makes the deployment one command with a read-only
rehearsal, and extends the pipeline from "test" to "test, then deploy". This section covers the
infrastructure part; the full guide is [`docs/deployment.md`](../deployment.md).

> **Final state (2026-12-15): the app runs on GKE with the code of `main` at `a6be493`, and continuous
> deployment is frozen.** That commit, the merge of pull request 39 (the trends page's projection), was rolled
> out by `deploy` run 24, started by hand on 2026-12-15 at 02:45 UTC after the 11 jobs of `tests` run 145 had
> passed ([record](gke_final_rollout.txt)). Before it the cluster ran `ce23e75` (the agent's
> fixed queries, run 21) and `6b7514c` (the final integration, run 19, with the switch to data release
> `v3-20261213-d8896748`), both rolled out by hand on 2026-12-14. From 2026-12-12 09:38 UTC to 2026-12-14
> 01:52 UTC every push to `main` whose tests passed was rolled out by itself (eight pushes); since then the
> repository variable `GKE_DEPLOY_ENABLED` is `false`, so a push is tested and its deploy run is skipped. For
> each rollout by hand the variable was `true` for about ten seconds, until the job had started
> ([how](../deployment.md#8-ci-and-continuous-deployment)).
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
> ([what was seen](../deployment.md#10-what-was-tested-where)).
> **It answers with the real Gemini model** (`gemini-3.8-flash` on Vertex AI, never fine-tuned: the tuned
> candidate of Milestone 3 did not beat it, so it was kept), since the cluster was switched for the showcase. Until then it answered with the offline
> fake LLM, and the GKE evidence files of 2026-12-12 are from that time. Its address is
> http://35.237.93.38 (plain HTTP, no domain), and the QR code for the showcase
> ([`fomosavior_qr.png`](../../slides_n_screenshots/fomosavior_qr.png)) leads to it. The address is the frontend
> Service's load balancer's own and is not reserved: it stays while that Service exists and would change if
> the Service were deleted and created again. The indexed content was reviewed on 2026-12-12
> ([result](../../src/rag/README.md#review-of-the-indexed-content)). The cluster costs money while it
> exists and is to be torn down after the showcase. Where a line says "local", read it as that and no more.

## What was built and where it was verified

| What | Where | Verified |
|---|---|---|
| Kubernetes manifests: three Deployments, the frontend as the only public entry and as the proxy for the API, network policies, probes that wait for the data | [`k8s/`](../../k8s/) ([README](../../k8s/README.md)) | on a local cluster (kind, Kubernetes 1.35 to 1.37), and on GKE since 2026-12-12 ([workloads](gke_workloads.txt), [identities and network policies](gke_safety.txt)) |
| The cluster and its identities as code (Pulumi): GKE Autopilot, Workload Identity, no keys | [`infra/`](../../infra/) ([README](../../infra/README.md)) | tests against mocks; `pulumi preview` with the network closed, and once with the project's credentials against an empty state (22 to create, no error). Applied on 2026-12-12: 22 created in 4 min 52 s, nothing that existed was replaced ([what it added](gke_resources.txt)) |
| One command: `scripts/deploy_gke.sh check`, `plan`, `deploy`, and `destroy` | [`scripts/deploy_gke.sh`](../../scripts/deploy_gke.sh) | 96 tests against stand-ins of gcloud, kubectl and pulumi; `check`, `plan`, `deploy`, `verify` and `scale-demo` run against the project on 2026-12-12 ([the deployment's output](gke_deploy.txt)), and `rollout` by the deploy workflow. `destroy` has not been run for real |
| The same deployment on your machine | [`scripts/k8s_local.sh`](../../scripts/k8s_local.sh) | run: [evidence](./) |
| CI: 70% coverage gate, infrastructure tests, the app on a Kubernetes cluster in every pull request | [`.github/workflows/test.yml`](../../.github/workflows/test.yml) | on GitHub: runs 112 to 117 (2026-12-12) passed all eleven jobs, the two new ones included, and so did run 145 for the final `main` (`a6be493`). Run 111, the first, had failed one check of `kubernetes` ([what it found](../testing.md#results)) |
| Continuous deployment: a push to `main` whose tests pass is built and rolled out to the cluster, with no key stored anywhere | [`.github/workflows/deploy.yml`](../../.github/workflows/deploy.yml) | **on from 2026-12-12 09:38 to 2026-12-14 01:52 UTC, frozen since** (then by hand only: runs 19, 21 and 24; [the last](gke_final_rollout.txt)): by 10:36 UTC on 2026-12-12 `deploy` runs 5, 7 and 8 had rolled out commits `54d2376`, `bf2cd05` and `40ea66a` (sign-in with GitHub's OIDC token, three images, rolling update, 11 of 11 checks, 4 to 5 minutes each); after each the pods ran the digests the job had pushed; an old run rolled out nothing; a run by hand worked ([how](../deployment.md#8-ci-and-continuous-deployment), [first run](cd_first_run.txt), [the cluster after](cd_cluster.txt), [third run and the half hour after it](cd_third_run.txt)) |
| Scaling: frontend replicas up and down with requests running | `scripts/k8s_local.sh scale-demo`, `scripts/deploy_gke.sh scale-demo` | local: 1 -> 3 -> 1, every request answered ([output](local_scale_demo.txt)). GKE: 2 -> 4 -> 2, 753 of 753 requests answered ([output](gke_scale_demo.txt)) |
| Coverage and what is not tested | [`docs/testing.md`](../testing.md) | measured on this branch |

Screenshots of the final state (2026-12-15): the Actions page with the skipped and the hand-started deploy runs,
`tests` run 147, `deploy` run 24, the console's Workloads page and the live pages
([evidence](README.md#screenshots-of-the-final-deployment-2026-12-15)).

**The model is off unless someone switches it on.** For the showcase the team switched it on: the cluster
answers with `gemini-3.8-flash`, which was never fine-tuned, and no tuned model (`LLM_ANSWER_MODEL` is not set). A new cluster answers with the offline fake LLM. The
setting lives in the cluster, not in a file, so no merge and no redeployment can change it; switching the
real model on takes a reviewed change to the agent's permissions and one explicit command that asks for
confirmation, and `scripts/deploy_gke.sh llm fake` stops every model call again
([how](../deployment.md#7-which-model-answers)). No fine-tuning, benchmark run or model call is part of
any script or workflow added here.

## Requirements, item by item

Requirements as the [course page](https://harvard-iacs.github.io/2026-AC215/milestone5/) states them, read
again on 2026-12-11. Pulumi and the one-command deployment are not on that page: they are engineering the
team chose to add, after the Milestone 4 review asked why deploying took several commands.

| # | Requirement | Owner | Implementation | Evidence | Status | Remaining |
|---|---|---|---|---|---|---|
| 1 | Deploy the application to a Kubernetes cluster | Zun (first manifests: Monica) | [`k8s/`](../../k8s/), [`infra/`](../../infra/), [`scripts/deploy_gke.sh`](../../scripts/deploy_gke.sh) | GKE: [`gke_deploy.txt`](gke_deploy.txt), [`gke_workloads.txt`](gke_workloads.txt), [`gke_verify.txt`](gke_verify.txt); local cluster: [`docs/ms5_evidence/`](./) | IMPLEMENTED; VERIFIED LOCALLY AND ON GKE (2026-12-12, with the fake LLM; since 2026-12-13 with `gemini-3.8-flash`; final rollout of `a6be493` on 2026-12-15: [record](gke_final_rollout.txt)) | tear-down after the showcase (`destroy`) |
| 2 | Demonstrate scaling by hand; commands and screenshots or logs | Zun | `scale-demo` in both scripts; commands in [`docs/deployment.md`](../deployment.md#9-scaling) | [`gke_scale_demo.txt`](gke_scale_demo.txt), [`local_scale_demo.txt`](local_scale_demo.txt); the console's Workloads page after the final rollout ([screenshot](gke_workloads_console.png), not taken during a scaling run) | IMPLEMENTED; VERIFIED LOCALLY AND ON GKE (logs) | none |
| 3 | Unit tests across every container | all; workflow: Zun | jobs `test` (corpus, rag, agent, training), `frontend`, `infra` | [`docs/testing.md`](../testing.md); GitHub runs 112 and 145 (the final `main`) | IMPLEMENTED; VERIFIED LOCALLY AND ON GITHUB | none |
| 4 | Integration tests across the exposed API on every pull request | Zun, Ivy | jobs `e2e`, `e2e-retrieval` (docker compose) and `kubernetes` (kind) | [`local_test.txt`](local_test.txt), [`local_playwright.txt`](local_playwright.txt); GitHub runs 112 and 145 (the final `main`) | IMPLEMENTED; VERIFIED LOCALLY AND ON GITHUB | none (the first run on GitHub found a fault in the checks' timing: [`docs/testing.md`](../testing.md#results)) |
| 5 | Deploy to the cluster when changes are merged into `main` | Zun | [`.github/workflows/deploy.yml`](../../.github/workflows/deploy.yml), [`scripts/deploy_gke.sh rollout`](../../scripts/deploy_gke.sh) | [`cd_first_run.txt`](cd_first_run.txt), [`cd_second_run.txt`](cd_second_run.txt), [`cd_cluster.txt`](cd_cluster.txt), [`cd_guards.txt`](cd_guards.txt), [`cd_third_run.txt`](cd_third_run.txt); GitHub runs 115 to 117 (`tests`), 5, 7 and 8 (`deploy`); 19, 21 and 24 (`deploy` by hand, [the last](gke_final_rollout.txt)); screenshots of [the Actions page](github_actions_history.png) and of [run 24](github_deploy_run_24.png) | IMPLEMENTED; VERIFIED ON GITHUB AND GKE (2026-12-12: three pushes rolled out automatically by 10:36 UTC, with the fake LLM; eight by 2026-12-13). FROZEN since 2026-12-14 01:52 UTC (`GKE_DEPLOY_ENABLED=false`): a push is tested, not rolled out | a failed rollout and the way back have not been tried on GKE; while the switch is on, no reviewer stands between a push and the public app ([limits](../deployment.md#limits-to-know)) |
| 6 | At least 70% line coverage of the API and backend | all; gate: Zun | `--cov-fail-under=70` in job `test` | [`docs/testing.md`](../testing.md); GitHub runs 112 and 145 (the final `main`) | IMPLEMENTED; VERIFIED LOCALLY AND ON GITHUB | none |
| 7 | Document what functions and modules lack testing | Zun, with each service's owner | [`docs/testing.md`](../testing.md) | the list itself | IMPLEMENTED AND VERIFIED LOCALLY | owners to confirm their parts (`src/rag` and the content filter: measured again and confirmed on 2026-12-12, the `src/agent` row once more on 2026-12-13, Monica) |
| 8 | ML workflow: data preprocessing in the pipeline | Jacky | `build_data` step, [`src/training/training/pipeline.py`](../../src/training/training/pipeline.py) | [`pipeline_rehearsal.txt`](pipeline_rehearsal.txt) (the step run offline on 2026-12-15); [Milestone 3 runs](../project-history.md#milestone-3-runs-evidence-and-results) | IMPLEMENTED IN THE PIPELINE: the first step of `fomosavior-finetune`; run for real on 2026-11-11 and 2026-11-12, run again offline on 2026-12-15 | see 11 |
| 9 | ML workflow: model training | Jacky | `tune` step (Vertex AI tuning job) | Milestone 3 runs of 2026-11-11 and 2026-11-12; the compiled pipeline in [`pipeline_rehearsal.txt`](pipeline_rehearsal.txt) | IMPLEMENTED IN THE PIPELINE: `tune` follows `build_data` and feeds `evaluate tuned` and the gate; last run 2026-11-12; not run in Milestone 5, by the team's safety rules after the project's suspension | REQUIRES INSTRUCTOR APPROVAL: is evidence of the earlier real runs plus an offline rehearsal enough? |
| 10 | ML workflow: evaluation | Jacky | `evaluate` step; `agent evaluate` with the circuit breaker and the caps of December 11 | reports in [`benchmark/evaluation/`](../../benchmark/evaluation/); the compiled pipeline in [`pipeline_rehearsal.txt`](pipeline_rehearsal.txt) | IMPLEMENTED IN THE PIPELINE: three `evaluate` steps (deployed, base, tuned) feed the promotion gate; last run 2026-11-12; not run in Milestone 5, by the team's safety rules | as 9 |
| 11 | Automated retraining and deployment, triggered by new data or code | Ivy | `python -m training.retrain check`: rebuilds the tuning files offline and compares their sha256 with the last run's ([`last_tuning.json`](../../benchmark/evaluation/last_tuning.json)); new data or a changed prompt makes retraining due and prints the plan ([how](../../benchmark/evaluation/promotion_gate.md#automated-retraining-and-the-deployment-decision-milestone-5)) | [`local_retrain.txt`](local_retrain.txt): retraining is due since commit `0d1a0ff`; its tests | IMPLEMENTED AS OFFLINE CHANGE DETECTION; VERIFIED LOCALLY. NOT triggered by CI/CD: a person runs the check and decides; no workflow starts training or evaluation, by the team's rules | an authorised run of the plan, if the team decides to retrain |
| 12 | Only models that meet the thresholds are deployed; metrics and thresholds documented | Ivy, Jacky | [`gate.py`](../../src/training/training/gate.py) (five criteria; behaviour pooled over runs), `python -m training.retrain decide` writes the decision and exits 0 only to promote; metrics and thresholds in [`promotion_gate.md`](../../benchmark/evaluation/promotion_gate.md); since 2026-12-15 also the pipeline's last step (`gate`: decision only, deploys nothing) | [`local_retrain.txt`](local_retrain.txt); its tests; the Milestone 3 result (the tuned model did not beat the base model, so the base model serves); [`pipeline_rehearsal.txt`](pipeline_rehearsal.txt) | IMPLEMENTED AS A DECISION; VERIFIED LOCALLY. The gate writes promote or keep and the model setting to apply; it is NOT connected to automatic deployment. Criterion 2 is pooled over runs since Milestone 5. Decision unchanged: keep the base model, which GKE serves (`gemini-3.8-flash`) | a person applies a decision to the cluster's model setting (`LLM_ANSWER_MODEL`); no automatic step |
| 13 | The app is hosted on GCP or AWS and reachable at a public URL | Zun, Ivy | the frontend Service's address on GKE | [`gke_verify.txt`](gke_verify.txt) | IMPLEMENTED: http://35.237.93.38, reachable over HTTP since 2026-12-12; answered with the fake LLM until the switch for the showcase, now with the real base model `gemini-3.8-flash`. The showcase's QR code leads to it (item 14) | a domain if HTTPS is wanted; the address is the load balancer's own, not a reserved one. The indexed content was reviewed on 2026-12-12 (Monica): 397 of 139,307 chunks are withheld by the content filter ([result](../../src/rag/README.md#review-of-the-indexed-content), [report](index_audit.json)) |
| 14 | QR code to the application | Ivy | [`fomosavior_qr.png`](../../slides_n_screenshots/fomosavior_qr.png), [`.svg`](../../slides_n_screenshots/fomosavior_qr.svg) | decoded on 2026-12-14: both files hold `http://35.237.93.38` | IMPLEMENTED: the code leads to the address of item 13 | it has to be made again if that address changes (the Service created anew, or a domain) |
| 15 | README: prerequisites, setup, deployment, usage, known issues | all | [`README.md`](../../README.md): Quick start, What you can ask, Deployment and Known limitations; the details in [`docs/deployment.md`](../deployment.md), [`k8s/README.md`](../../k8s/README.md) and [`src/rag/README.md`](../../src/rag/README.md#milestone-5-retrieval-on-kubernetes-and-a-review-of-what-is-indexed) | | IMPLEMENTED: on 2026-12-15 the README became the product's front page with the four parts the course asks for; this table and the history of the milestones moved to `docs/` | none |
| 16 | Six-minute video | team | [on YouTube](https://youtu.be/DMSzrWrb3ao), unlisted | YouTube served the video's details to a request without a login on 2026-12-15 (oEmbed, last at 10:11 UTC); its length, resolution and playback were not checked here | PREPARED: a video is on YouTube. PUBLISHED: unlisted, open to anyone with the link. SUBMITTED TO THE COURSE: not known from the repository | the course portal takes the video file, MP4 at 720p or more, by 22:00 ET on 2026-12-15 (course page, read again on 2026-12-15); to be confirmed by the team |
| 17 | Blog post, 600 to 800 words | team | a pull request to the course's projects site: [Harvard-IACS/AC215-Projects#48](https://github.com/Harvard-IACS/AC215-Projects/pull/48), with the post and five pictures; its official address, linked from the README: https://harvard-iacs.github.io/AC215-Projects/projects/ac215-fall-2026/fomosavior/ | the pull request was merged on 2026-12-15 at 11:18 UTC; at 20:46 and 21:14 UTC that address answered 200 with the post ("FOMOsavior — AC215 Student Projects", five pictures, links to the repository and the video) | PREPARED: yes (about 740 words of text by a rough count). PUBLISHED: YES, on the course's projects site. SUBMITTED TO THE COURSE: not known from the repository | a blog post link in the course portal by 22:00 ET on 2026-12-15 |
| 18 | Self and peer review forms | each member | | | TEAMMATE DEPENDENCY | |

Known limitations of the Kubernetes deployment are listed in [`k8s/README.md`](../../k8s/README.md#known-limitations),
and the safety items that are still open, with their owners, in
[`docs/deployment.md`](../deployment.md#14-open-safety-items).
