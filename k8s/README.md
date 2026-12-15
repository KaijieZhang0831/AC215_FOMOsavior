# Kubernetes deployment (Milestone 5)

The app on Kubernetes: the same three images as docker compose and Cloud Run, as three Deployments. This
folder describes what runs. [`scripts/k8s_local.sh`](../scripts/k8s_local.sh) runs it on a cluster on your own
machine; [`scripts/deploy_gke.sh`](../scripts/deploy_gke.sh) runs it on GKE Autopilot in the team's Google
Cloud project, where the cluster and its identities are declared in [`infra/`](../infra/) (Pulumi).
Commands, prerequisites, cost and clean-up for GKE: [`docs/deployment.md`](../docs/deployment.md).

> **Status (2026-12-15, final).** Verified on a local cluster (kind, Kubernetes 1.35 to 1.37): every check of
> `scripts/k8s_local.sh test`, the scaling demonstration, the failure drills and the browser tests of
> `src/frontend/e2e`. **Applied to GKE on 2026-12-12** (Autopilot, Kubernetes 1.36.6, code of commit
> `c1bb58f`): three Deployments ready with the real data and the whole vector index, the two network policies
> enforced, scaling 2 -> 4 -> 2 with every request answered. From that day until 2026-12-14 01:52 UTC a push to
> `main` rolled these manifests out by itself, with the images of that commit (seen three times by 10:36 UTC;
> during the first two rolling updates every request from outside was answered, the third was not watched;
> what the autoscaler did after it is under [Known limitations](#known-limitations)). Since then continuous
> deployment is frozen and a rollout is started by hand; the last, on 2026-12-15, put `a6be493` on the
> cluster. It answered with the offline fake LLM until 2026-12-13 and with `gemini-3.8-flash` on Vertex AI
> since. Outputs:
> [`docs/ms5_evidence/`](../docs/ms5_evidence/).

## What runs

```
                 the only address reachable from outside
                                 │
                 ┌───────────────▼────────────────┐
                 │ Service frontend               │   local: NodePort -> http://127.0.0.1:8080
                 │                                │   GKE:   LoadBalancer (one public IPv4 address)
                 └───────────────┬────────────────┘
                 ┌───────────────▼────────────────┐
                 │ Deployment frontend (N pods)   │   nginx: the React page, and three API requests
                 │   /            the page        │   forwarded to agent-api:
                 │   /healthz     nginx itself    │     POST   /api/ask
                 │   /api/...     ───────────────┐│     DELETE /api/sessions/<id>
                 └────────────────────────────────┘│     GET    /api/health
                                 ┌─────────────────┘
                 ┌───────────────▼────────────────┐
                 │ Service agent-api (ClusterIP)  │   inside the cluster only
                 │ Deployment agent-api (1 pod)   │   FastAPI, DuckDB, the configured LLM
                 └───────────────┬────────────────┘
                                 │ POST /retrieve
                 ┌───────────────▼────────────────┐
                 │ Service rag-api (ClusterIP)    │   inside the cluster only
                 │ Deployment rag-api (1 pod)     │   FastAPI, Chroma, MiniLM embeddings
                 └────────────────────────────────┘
```

| Path | What it holds |
|---|---|
| [`base/`](base/) | what is the same everywhere: the three Deployments and Services, their probes and resources, the nginx configuration of the frontend, two network policies, two disruption budgets, the settings every cluster shares |
| [`overlays/local/`](overlays/local/) | a kind cluster on your machine: synthetic data, sample index, `FOMO_LLM=fake` as a file, NodePort |
| [`overlays/gke/`](overlays/gke/) | GKE: data and index from the project's bucket, Workload Identity, images from Artifact Registry, a load balancer |

The overlays are [Kustomize](https://kustomize.io/) (part of `kubectl`): `kubectl kustomize k8s/overlays/gke`
prints what would be applied.

## Decisions

- **Only the frontend is reachable from outside.** `agent-api` and `rag-api` are ClusterIP Services, and
  [`base/network-policy.yaml`](base/network-policy.yaml) lets only the frontend's pods open a connection to
  `agent-api` and only `agent-api`'s to `rag-api`. The frontend's nginx
  ([`base/frontend-nginx.conf`](base/frontend-nginx.conf)) forwards three requests of the API and answers
  404 for the rest, so `/docs`, `/openapi.json` and the retrieval service have no route. A ClusterIP alone
  does not stop anyone from asking questions through the page: that is what the request limits are for.
- **Request limits are always on.** The limits of `POST /ask` (`src/agent/agent/ratelimit.py`: 10 questions a
  minute per client, 30 a minute and 200 a day in total) are written into
  [`base/agent-api.env`](base/agent-api.env) rather than left to the code's defaults, which are off with the
  fake LLM. The limiter's "client" is the address nginx saw, which it appends to `X-Forwarded-For`
  (`FOMO_FORWARDED_HOPS=1`), so a caller cannot choose its own identity with that header. On GKE the
  frontend Service keeps the caller's address (`externalTrafficPolicy: Local`).
- **`agent-api` has one replica.** Conversation memory and the request limits live in its process. A second
  replica would split conversations and double the limits. The scaling demonstration therefore changes the
  frontend, which is stateless.
- **An eviction cannot take the only pod of `agent-api` or of `rag-api`.** A rolling update starts the new
  pod before the old one stops. An eviction (the cluster autoscaler emptying a node, a drain) deletes first.
  Each of the two therefore has a PodDisruptionBudget of at least one available pod
  ([`base/disruption-budgets.yaml`](base/disruption-budgets.yaml)), which leaves none to evict. The frontend
  has two pods and no budget: one may go while the other serves.
- **A pod counts as started only with its data.** The start-up probes ask the service itself: `agent-api`
  must report that its database exists, `rag-api` that its index holds chunks. Until then the old pod keeps
  serving (`maxUnavailable: 0`), so a rollout with a wrong setting stops instead of replacing a working app.
  No probe calls `/ask`: `GET /health` builds its answer without a model call.
- **No data volumes to manage.** Each pod downloads what it serves into an `emptyDir` of its own when it
  starts (GKE) or builds it (local). No two pods write to the same DuckDB or Chroma files.
- **No key files.** On GKE the pods use Workload Identity
  ([`overlays/gke/workload-identity.yaml`](overlays/gke/workload-identity.yaml)); locally they need no
  credentials at all. No pod mounts a Kubernetes API token.

## Which model answers

`agent-api` reads `FOMO_LLM` from a ConfigMap named `agent-llm`, and from nowhere else. Without that
ConfigMap the pod does not start.

| Cluster | Where `agent-llm` comes from | Value |
|---|---|---|
| local | a file of the overlay ([`overlays/local/kustomization.yaml`](overlays/local/kustomization.yaml)) | `fake`, always |
| GKE | **not a file.** `scripts/deploy_gke.sh` creates it once, when the cluster has none | `fake` until someone runs `scripts/deploy_gke.sh llm vertex`; on the team's cluster `vertex` since 2026-12-13 |

On GKE no manifest, no redeployment and no merge to `main` can change the setting, in either direction:
a real model is switched on by one explicit command that asks for confirmation, and
`scripts/deploy_gke.sh llm fake` switches it off again at once and stays off through later deployments
(it stops the running `agent-api` pod before it starts the next one, so questions fail for the few minutes
in between instead of reaching the model).
A second lock sits in the infrastructure: while `vertexAccess` is `false` in
[`infra/Pulumi.gke.yaml`](../infra/Pulumi.gke.yaml), the identity `agent-api` runs as has no permission to
call Vertex AI at all. The team's stack has had it `"true"` since 2026-12-13 (pull request 32). Which model and which endpoint it would be (`LLM_MODEL`, `GCP_LOCATION`) are ordinary
reviewed settings in [`overlays/gke/agent-api.env`](overlays/gke/agent-api.env).

Not wired into the scripts: the OpenAI-compatible provider (`FOMO_LLM=openai`, `src/agent/README.md`). The
team's decision for Milestone 5 is Gemini or the fake LLM. The Deployment still reads `OPENAI_API_KEY` from an
optional Secret `llm-keys`, so that provider can be set up by hand if the team ever decides to.

## Local cluster

Needs Docker, [kind](https://kind.sigs.k8s.io/) and `kubectl`. No Google login, no model, no cloud resource.

```bash
scripts/k8s_local.sh up            # cluster fomo-local, images, manifests; then http://127.0.0.1:8080
scripts/k8s_local.sh test          # the public entry, one question of each kind, what is NOT reachable, network policies
scripts/k8s_local.sh limits        # ask until POST /api/ask answers 429; a made-up X-Forwarded-For does not help
scripts/k8s_local.sh scale-demo    # 1 -> 3 -> 1 frontend replicas while GET /healthz keeps being asked
scripts/k8s_local.sh failures      # a deleted pod, a rollout under load, an image that does not exist, no retrieval
scripts/k8s_local.sh down          # delete the cluster
```

The browser tests of `src/frontend/e2e` run against it too (they expect the sample chunks packaged with the
agent, so switch the retriever first):

```bash
scripts/k8s_local.sh retriever fake
cd src/frontend && E2E_BASE_URL=http://127.0.0.1:8080 E2E_API_URL=http://127.0.0.1:8080/api npx playwright test
```

Every `kubectl` call of the script names the context `kind-fomo-local`, so it cannot touch another cluster.
On Windows run it from Git Bash.

## Scaling

The frontend is the Deployment to scale: it holds no state.

```bash
kubectl get deployment frontend -n fomo
kubectl scale deployment/frontend -n fomo --replicas 4      # up
kubectl rollout status deployment/frontend -n fomo
kubectl get pods -n fomo -l app=frontend -o wide
kubectl scale deployment/frontend -n fomo --replicas 2      # and down again
```

`scripts/k8s_local.sh scale-demo` (local) and `scripts/deploy_gke.sh scale-demo` (GKE) run these with a load of
`GET /healthz` in the background and print the pods before, during and after, and the replies by status.
The load never goes to `/api/ask`, so it makes no model call even when a real model is switched on.

## Known limitations

- **HTTP only on GKE.** A certificate needs a domain name, which the project does not have. With a domain:
  an Ingress with a Google-managed certificate in front of the same frontend Service.
- **State in the `agent-api` pod.** A rollout or a restart of `agent-api` forgets the conversations in
  progress and resets the counters of the request limits. That is also why the daily cap is a soft one.
- **The request limits count questions, not model calls or tokens.** A question is 2 to 4 model calls. There
  is a stop after a refused model call in the serving path: the first 403 stops every later model call of
  the pod until it restarts, and `/api/health` shows it in `model_stopped` (owner: agent; see
  `docs/deployment.md`, "Which model answers").
- **Scaling is manual.** There is no HorizontalPodAutoscaler. A rollout (by hand or by the deploy workflow)
  applies the manifest again and so puts the frontend back to two replicas.
- **Autopilot moves pods.** When the cluster autoscaler removes a node, the pods on it are deleted and start
  again on another node. On 2026-12-12 it did that seven times to a frontend pod, with the other one serving,
  and three times to `agent-api`, all three in the half hour after one rollout
  ([`docs/deployment.md`](../docs/deployment.md#10-what-was-tested-where) has the times, and what of it was
  measured and what is inferred). `agent-api` and `rag-api` have a disruption budget since
  ([Decisions](#decisions)). On a local cluster an eviction of either pod is refused with it, and on GKE the
  autoscaler was seen to leave the two alone: eight hours and two rollouts on 2026-12-12, with the budget named
  as its reason in its own log ([`gke_budgets.txt`](../docs/ms5_evidence/gke_budgets.txt)). The frontend has no
  budget and is still moved now and then. A budget does not
  help when a node fails, and GKE's documentation says a node upgrade waits for a budget for up to an hour and
  then goes on.
- **`rag-api` has one replica**, each replica holds the whole index in memory (about 4 GiB on GKE), and it
  downloads the index again whenever its pod starts.
- **The moment after a pod is ready.** A Service sends to a new pod a moment after the pod is reported ready
  (0.6 to 1.1 s, measured on a local cluster). A question that arrives in that moment, with `rag-api` just
  started, is answered without the passages `rag-api` would have found, and its trace says so; the next
  question has them. The scripts wait for that moment to pass before they check anything.
- **Cost.** The GKE cluster and its load balancer cost money while they exist, also when idle
  (`docs/deployment.md`, "Cost"). `scripts/deploy_gke.sh destroy` is written to remove them; it has not been
  run against GKE yet (`docs/deployment.md`, "Clean-up").
