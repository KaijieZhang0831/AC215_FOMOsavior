# Milestone 5 evidence

Outputs of commands that were actually run, kept as text. Each file starts with what was run, at which commit
and when. Nothing here was run on GKE: no GKE cluster exists yet ([`../deployment.md`](../deployment.md)).
When the cluster is deployed, its outputs and screenshots belong in this folder next to these.

| File | Command | What it shows |
|---|---|---|
| [`local_up.txt`](local_up.txt) | `scripts/k8s_local.sh up` | the manifests applied to a local Kubernetes cluster (kind), every pod ready |
| [`local_test.txt`](local_test.txt) | `scripts/k8s_local.sh test` | 28 checks: the page, the API through the frontend's proxy, one question of each kind, what is not reachable from outside, the network policies, no credentials in the pods |
| [`local_playwright.txt`](local_playwright.txt) | `npx playwright test` against the cluster | the six browser tests of `src/frontend/e2e` pass through the Kubernetes deployment |
| [`local_scale_demo.txt`](local_scale_demo.txt) | `scripts/k8s_local.sh scale-demo` | **scaling**: frontend 1 -> 3 -> 1 replicas, the pods before, during and after, and 300 of 300 requests answered meanwhile |
| [`local_failures.txt`](local_failures.txt) | `scripts/k8s_local.sh failures` | a deleted pod is replaced; `agent-api` is replaced under load with no failed request; a rollout to a missing image leaves the old pod serving and is undone; without the retrieval service questions are still answered |
| [`local_limits.txt`](local_limits.txt) | `scripts/k8s_local.sh limits` | the request limit of `POST /api/ask` through the proxy: 429 with `Retry-After`, and a made-up `X-Forwarded-For` does not get around it |
| [`local_status.txt`](local_status.txt) | `scripts/k8s_local.sh status` | Deployments, pods, Services and network policies afterwards |
| [`pulumi_preview_offline.txt`](pulumi_preview_offline.txt) | `pulumi preview` in `infra/` | the real Google provider accepts the program: 22 to create. Run with a local state, no credentials and the network closed, so it reached nothing |
| [`gke_check_readonly.txt`](gke_check_readonly.txt) | `scripts/deploy_gke.sh check` | read-only against the project on 2026-12-12: every tool present, project active, billing on, data version and vector index present (139,307 chunks), 8 external addresses free, no cluster yet, three Cloud Run services still public |
| [`gke_plan_readonly.txt`](gke_plan_readonly.txt) | `scripts/deploy_gke.sh plan` | read-only: the same check, then `pulumi preview` with the project's credentials against an empty state on the laptop: 22 to create, no error; the three images that would be built and the Kubernetes objects that would be applied. Nothing was created |

All of the `local_*` files come from one run on a Windows laptop (Docker Desktop, kind 0.33, Kubernetes
1.37.0) on 2026-12-12, after the review fixes, with synthetic data and the offline fake LLM: no model was
called and no cloud project was involved. (An earlier run of the same checks, on Kubernetes 1.36.4 before
those fixes, gave the same results; its files are in this folder's history.)
To repeat them: `scripts/k8s_local.sh up`, then the command in each file's third line.
