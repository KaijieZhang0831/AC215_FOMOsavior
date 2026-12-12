# Milestone 5 evidence

Outputs of commands that were actually run, kept as text. Each file starts with what was run, at which commit
and when. The `gke_*` files of the first table are from the real cluster of 2026-12-12
([`../deployment.md`](../deployment.md)); screenshots of the console for the video belong next to them and are
not taken yet.

## On GKE (2026-12-12, project `ac215-508704`, cluster `fomo`, code of commit `c1bb58f`)

The app answered with the offline fake LLM throughout: no model was called, and what these files show about
answers is that the path works, not how good a real model's answers are. The address in them is the cluster's
load balancer; it is not announced as the showcase address (see the README's status).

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
| [`pulumi_preview_offline.txt`](pulumi_preview_offline.txt) | `pulumi preview` in `infra/` | the real Google provider accepts the program: 22 to create. Run with a local state, no credentials and the network closed, so it reached nothing |
| [`gke_check_readonly.txt`](gke_check_readonly.txt) | `scripts/deploy_gke.sh check` | read-only against the project on 2026-12-12: every tool present, project active, billing on, data version and vector index present (139,307 chunks), 8 external addresses free, no cluster yet, three Cloud Run services still public |
| [`gke_plan_readonly.txt`](gke_plan_readonly.txt) | `scripts/deploy_gke.sh plan` | read-only: the same check, then `pulumi preview` with the project's credentials against an empty state on the laptop: 22 to create, no error; the three images that would be built and the Kubernetes objects that would be applied. Nothing was created |

All of the `local_*` files come from one run on a Windows laptop (Docker Desktop, kind 0.33, Kubernetes
1.37.0) on 2026-12-12, after the review fixes, with synthetic data and the offline fake LLM: no model was
called and no cloud project was involved. (An earlier run of the same checks, on Kubernetes 1.36.4 before
those fixes, gave the same results; its files are in this folder's history.)
To repeat them: `scripts/k8s_local.sh up`, then the command in each file's third line.
