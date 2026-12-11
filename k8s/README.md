# Kubernetes deployment (Milestone 5)

The app on a Kubernetes cluster: GKE Autopilot in the team's Google Cloud project. The manifests here
describe what runs; [`scripts/deploy_gke.sh`](../scripts/deploy_gke.sh) creates the cluster and applies
them. The Cloud Run deployment of Milestones 3 and 4 (`scripts/deploy_cloudrun.sh`, `scripts/deploy_rag.sh`)
is separate and keeps working.

> **Status.** The manifests and the script were written and checked offline (`deploy_gke.sh render`, YAML
> parsing). They have not been applied to a cluster yet. This note goes away with the first deployment.

## What runs

```
browser ──► Ingress (one public address, Google Cloud load balancer)
              ├── /ask, /sessions/*, /health, /docs  ──► Service agent-api ──► Deployment agent-api (1..N pods)
              │                                                │  POST /retrieve, inside the cluster
              │                                                ▼
              │                                          Service rag-api ──► Deployment rag-api (1 pod)
              └── everything else                  ──► Service frontend  ──► Deployment frontend (2 pods)
```

| File | Objects | Notes |
|---|---|---|
| `namespace.yaml` | Namespace `fomo` | everything below lives in it |
| `config.yaml` | ConfigMaps `agent-api`, `rag-api` | the services' settings; no secrets |
| `agent-api.yaml` | ServiceAccount, Deployment, Service, BackendConfig | the API behind `POST /ask` (`src/agent`) |
| `rag-api.yaml` | ServiceAccount, Deployment, Service | the retrieval service (`src/rag`); reachable only inside the cluster |
| `frontend.yaml` | Deployment, Service | the page, served by nginx (`src/frontend`) |
| `ingress.yaml` | Ingress `fomo` | the public address and the routing |

How the pods get what they need:

- **Images**: Artifact Registry (`us-east1-docker.pkg.dev/<project>/fomo/{agent,rag,frontend}:<git commit>`),
  built by Cloud Build. The same Dockerfiles as for docker compose and Cloud Run.
- **Data**: there are no data volumes to manage. At start-up `agent-api` downloads the newest published data
  version (`fomo.duckdb`, `docs.jsonl.gz`) and `rag-api` the newest vector index from the bucket into an
  `emptyDir`, as on Cloud Run. The start-up probes give them 5 and 10 minutes for that; a pod receives
  traffic only once `GET /health` answers.
- **Credentials**: Workload Identity. The Kubernetes service accounts `fomo/agent-api` and `fomo/rag-api`
  act as the Google service accounts `fomo-agent-api` (Vertex AI user, bucket reader) and `fomo-rag-api`
  (bucket reader). No key file is in an image, a manifest or the repository.
- **The page and the API share one address**: the frontend image is built with `VITE_API_URL=/`, so the page
  calls `/ask` on the address it was loaded from and the Ingress routes it to `agent-api`.

The `__PLACEHOLDERS__` in the manifests (project, image tag, bucket, index, model) are filled in by the
script. `scripts/deploy_gke.sh render` prints the manifests as they would be applied.

## Deploy

Needs `gcloud` (logged in, project set) and `kubectl`. From the repo root:

```bash
scripts/deploy_gke.sh setup     # once: APIs, cluster (about 10 minutes), service accounts
scripts/deploy_gke.sh deploy    # build the images, apply k8s/, wait for the pods; prints http://<address>
scripts/deploy_gke.sh status    # pods, services, Ingress
```

`deploy` again redeploys after a code change: new images are tagged with the git commit, and each Deployment
replaces its pods one at a time (`maxUnavailable: 0`), so the app keeps answering. A new load balancer needs a
few minutes after the address is printed before it answers.

To run `agent-api` on an OpenAI-compatible API instead of Gemini (`src/agent/README.md`):
`FOMO_LLM=openai LLM_MODEL=<name> OPENAI_BASE_URL=<url> scripts/deploy_gke.sh deploy`. The key is copied
from Secret Manager (`openai-api-key`) into the Kubernetes secret `llm-keys`.

## Scaling demonstration

```bash
scripts/deploy_gke.sh load 180 &   # load: GET /health for 3 minutes, 20 requests at a time
scripts/deploy_gke.sh scale 3      # 1 -> 3 agent-api pods; prints the pods before and after
scripts/deploy_gke.sh scale 1      # back down
wait                               # the load ends and prints the replies by status (all 200 expected)
```

`scale N` is `kubectl scale deployment/agent-api --namespace fomo --replicas N` followed by
`kubectl rollout status`. The load goes to `GET /health` only: it passes through the load balancer and
reaches every `agent-api` pod, and it makes no model call. Do not use `/ask` as load: every question costs
several model calls ([Known limitations](#known-limitations)).

Watch it in a second terminal: `kubectl get pods --namespace fomo --watch`.

## Known limitations

- **State in the pods.** Conversation memory and the request limits of `POST /ask`
  (`src/agent/agent/ratelimit.py`) live in each `agent-api` process. The load balancer keeps one client
  address on one pod (`BackendConfig`, `CLIENT_IP` affinity), so a conversation stays together while the
  pods stay the same; scaling or a redeploy can move a client and lose its conversation. With N replicas
  the limits for all clients are up to N times the configured values.
- **HTTP only.** A certificate needs a domain name. The Cloud Run services have HTTPS addresses.
- **Scaling is manual.** There is no HorizontalPodAutoscaler.
- **`rag-api` has one replica.** Each replica holds the whole index (about 4 GiB of memory).
- **Cost.** The cluster, three services and a load balancer cost money while they exist, also when idle.
  `scripts/deploy_gke.sh delete` removes all of it.
