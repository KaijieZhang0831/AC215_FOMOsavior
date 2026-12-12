# Deployment on Kubernetes (Milestone 5)

How FOMOsavior runs on Kubernetes: on a cluster on your own machine, and on Google Kubernetes Engine (GKE) in
the team's Google Cloud project `ac215-508704`. What the Kubernetes objects are is in
[`k8s/README.md`](../k8s/README.md); what Google Cloud resources are created is in
[`infra/README.md`](../infra/README.md). This page is the guide to running it.

> **Where things stand (2026-12-12).**
>
> | | State |
> |---|---|
> | Manifests, scripts, Pulumi program, CI and CD workflows | written; on `main` |
> | Local Kubernetes (kind) | **verified**: every check, scaling, failure drills, browser tests ([evidence](ms5_evidence/)) |
> | CI on GitHub | **passes**: run 112 (commit `a702b42`), all eleven jobs, among them the app on a kind cluster inside the runner. Run 111, the first, failed one check; [`testing.md`](testing.md#results) says why |
> | GKE | **deployed and verified on 2026-12-12** (code of commit `c1bb58f`): Autopilot cluster `fomo` in `us-east1`, Kubernetes 1.36.6, created by one run of `scripts/deploy_gke.sh deploy` in 12 minutes. Three Deployments ready, the real data and the whole vector index loaded, 9 of 9 checks, scaling 2 -> 4 -> 2 with 753 of 753 requests answered ([evidence](ms5_evidence/)) |
> | Deploy workflow | written, checked with actionlint, **switched off** (repository variable not set): on GitHub its job is skipped after each `tests` run. What it needs exists since the deployment ([section 8](#8-ci-and-continuous-deployment)) |
> | A real model on Kubernetes | **never called.** The cluster answers with the offline fake LLM, and `agent-api`'s identity has no role on Vertex AI |
>
> Where this page says "on GKE", it was seen on that cluster on 2026-12-12 unless it says otherwise. Not run
> against it yet: `rollout`, `llm`, `restart` and `destroy`. The cluster costs money while it exists
> ([section 11](#11-cost)); its tear-down is planned for the evening of December 16.

## Contents

1. [Architecture](#1-architecture)
2. [Prerequisites](#2-prerequisites)
3. [On your machine first](#3-on-your-machine-first)
4. [Deploy to GKE: one command](#4-deploy-to-gke-one-command)
5. [Infrastructure as code](#5-infrastructure-as-code)
6. [Identities and permissions](#6-identities-and-permissions)
7. [Which model answers](#7-which-model-answers)
8. [CI and continuous deployment](#8-ci-and-continuous-deployment)
9. [Scaling](#9-scaling)
10. [What was tested where](#10-what-was-tested-where)
11. [Cost](#11-cost)
12. [Clean-up](#12-clean-up)
13. [The old Cloud Run services](#13-the-old-cloud-run-services)
14. [Open safety items](#14-open-safety-items)

## 1. Architecture

```mermaid
flowchart TB
    user(["Browser"])
    subgraph gcp["Google Cloud project ac215-508704, region us-east1"]
        lb["Load balancer<br/>one public IPv4 address, HTTP"]
        subgraph gke["GKE Autopilot cluster fomo, namespace fomo"]
            fe["Deployment frontend, 2+ pods<br/>nginx: React page, proxy for /api"]
            agent["Deployment agent-api, 1 pod<br/>FastAPI, DuckDB, LLM client"]
            rag["Deployment rag-api, 1 pod<br/>FastAPI, Chroma, MiniLM"]
            llm[("ConfigMap agent-llm<br/>FOMO_LLM: fake, until switched")]
        end
        ar[("Artifact Registry<br/>fomo/agent, rag, frontend : git commit")]
        gcs[("Cloud Storage fomosavior-dvc-508704<br/>serving/ data versions, rag/ vector index")]
        vertex["Vertex AI, Gemini<br/>only when switched on"]
    end
    user -->|"http"| lb --> fe
    fe -->|"POST /api/ask, DELETE /api/sessions, GET /api/health"| agent
    agent -->|"POST /retrieve"| rag
    llm -.->|"env"| agent
    ar -.->|"image pull, node service account"| gke
    gcs -.->|"download at pod start, Workload Identity"| agent
    gcs -.->|"download at pod start, Workload Identity"| rag
    agent -.->|"generateContent, Workload Identity, off by default"| vertex
```

Solid arrows are requests while a question is answered; dotted ones are set-up. The same three Deployments
run on a local cluster without anything in the `gcp` box: the data is synthetic and built in the pods.

| Part | On GKE | Declared in |
|---|---|---|
| Public entry | Service `frontend`, type LoadBalancer | [`k8s/overlays/gke/frontend-service.yaml`](../k8s/overlays/gke/frontend-service.yaml) |
| Page and API proxy | nginx in the `frontend` pods; forwards three API requests, 404 for the rest of `/api` | [`k8s/base/frontend-nginx.conf`](../k8s/base/frontend-nginx.conf) |
| Agent API | 1 pod, ClusterIP, 1 vCPU and 4 GiB; downloads the newest data version at start | [`k8s/base/agent-api.yaml`](../k8s/base/agent-api.yaml), [`overlays/gke/agent-api.env`](../k8s/overlays/gke/agent-api.env) |
| Retrieval API | 1 pod, ClusterIP, 1 vCPU and 4 GiB; downloads the pinned index (139,307 chunks, 716 MB) at start | [`k8s/base/rag-api.yaml`](../k8s/base/rag-api.yaml), [`overlays/gke/rag-api.env`](../k8s/overlays/gke/rag-api.env) |
| Who may talk to whom | only frontend to agent-api, only agent-api to rag-api | [`k8s/base/network-policy.yaml`](../k8s/base/network-policy.yaml) |
| Cluster, identities | Autopilot cluster, four service accounts, Workload Identity | [`infra/fomo_infra/stack.py`](../infra/fomo_infra/stack.py) |
| Data, images | existing bucket and repository; never owned by this deployment | read by [`scripts/deploy_gke.sh check`](../scripts/deploy_gke.sh) |

## 2. Prerequisites

| For | You need |
|---|---|
| the local cluster | Docker, [kind](https://kind.sigs.k8s.io/docs/user/quick-start/#installation), `kubectl`, `curl`; on Windows, Git Bash |
| `check` on GKE | `gcloud` logged in (`gcloud auth login`), `gcloud config set project ac215-508704`, `kubectl`, `git`, `curl` |
| `plan`, `deploy`, `destroy` | the above, plus: `gcloud components install gke-gcloud-auth-plugin`, the [Pulumi CLI](https://www.pulumi.com/docs/install/), [uv](https://docs.astral.sh/uv/), `gcloud auth application-default login`, and a project owner's rights (see [section 6](#6-identities-and-permissions)) |

One command is honest only about what follows it. Before the first `deploy`, a person has to: install the
tools above, log in twice (`gcloud auth login` and `gcloud auth application-default login`), and confirm with
the billing account's owner that there are credits (the script can see that billing is enabled, not what is
left; the console shows it under Billing, Credits). The data and the vector index are already published in
the bucket; `check` verifies them.

On 2026-12-12 `check` and `plan` both ran clean against the project from a laptop with these tools: nothing
stands in the way, and the preview lists 22 things to create
([`gke_plan_readonly.txt`](ms5_evidence/gke_plan_readonly.txt)). Neither command creates or changes anything.

## 3. On your machine first

No Google login, no model, no cloud resource; about five minutes the first time (it builds three images).

```bash
scripts/k8s_local.sh up            # kind cluster fomo-local, images, k8s/overlays/local
scripts/k8s_local.sh test          # 28 checks through the public entry and inside the cluster
scripts/k8s_local.sh scale-demo    # frontend 1 -> 3 -> 1 while requests keep running
scripts/k8s_local.sh failures      # deleted pod, rollout under load, missing image, retrieval down
scripts/k8s_local.sh limits        # the request limit of POST /api/ask: 429 with Retry-After
scripts/k8s_local.sh down
```

Then open <http://127.0.0.1:8080>. Answers start with `[fake LLM]`: the offline stand-in runs one fixed query
on a synthetic database of seven repositories, so the page, the proxy, the API, retrieval and the database
are real and the model is not.

## 4. Deploy to GKE: one command

```bash
scripts/deploy_gke.sh check     # read-only: is everything in place?
scripts/deploy_gke.sh plan      # read-only: what would be created or changed?
scripts/deploy_gke.sh deploy    # do it. Asks for the project id first: it creates resources that cost money.
```

`deploy` runs these steps and stops at the first that fails. Run again, it creates nothing twice.

```mermaid
flowchart LR
    A["1 tools, login,<br/>project = ac215-508704"] --> B["2 billing, APIs,<br/>image repository"]
    B --> C["3 data version and<br/>vector index in the bucket"]
    C --> D{"4 type the<br/>project id"}
    D -->|"anything else"| X(["nothing changed"])
    D -->|"confirmed"| E["5 pulumi up:<br/>cluster, identities"]
    E --> F["6 build and push 3 images<br/>tagged with the commit"]
    F --> G["7 agent-llm = fake<br/>if the cluster has none"]
    G --> H["8 kubectl apply<br/>k8s/overlays/gke"]
    H --> I["9 wait for every pod<br/>(data and index download)"]
    I -->|"not ready in time"| R(["undo that rollout, exit 1"])
    I --> J["10 verify: page, proxy, health,<br/>chunk count, one fake-LLM question"]
    J --> K(["11 print the address"])
```

| Command | Changes anything? | Notes |
|---|---|---|
| no arguments, `render` | no | usage; the manifests as they would be applied |
| `check` | no | 2026-12-12 against the project, last at 05:08 UTC: nothing stands in the way ([output](ms5_evidence/gke_check_readonly.txt)) |
| `plan` | no (Pulumi holds a lock in its state bucket while it previews, once that bucket exists) | before a first deployment the preview runs against a throw-away state on your machine |
| `deploy` | yes, after confirmation | the first one, on 2026-12-12, took 12 minutes: 5 for the infrastructure, 4 for the three images, 3 until every pod had its data ([output](ms5_evidence/gke_deploy.txt)) |
| `rollout` | yes: images and Kubernetes objects only | what the deploy workflow runs; needs the cluster |
| `verify`, `status`, `url` | no | `verify` asks one question only while the fake LLM answers |
| `llm`, `llm fake`, `llm vertex` | the model setting | [section 7](#7-which-model-answers) |
| `scale N`, `scale-demo` | the frontend's replica count | [section 9](#9-scaling) |
| `destroy` | yes, after confirmation | [section 12](#12-clean-up) |

Safety properties of the script, each with a test in
[`infra/tests/test_deploy_script.py`](../infra/tests/test_deploy_script.py):

- **Wrong project: nothing happens.** The project is the one in
  [`infra/Pulumi.gke.yaml`](../infra/Pulumi.gke.yaml). If `gcloud` is set to another one, or `GCP_PROJECT` names
  another one, the script stops before its first request.
- **Confirmation.** `deploy` wants the project id typed, `destroy` wants `destroy-fomo`, `llm vertex` wants
  `real-model`. Without a terminal the word has to be in `FOMO_CONFIRM`, so a pipeline cannot stumble into
  one.
- **Policy refusals end the run.** If Google answers any request with a suspension or a policy message
  (`CONSUMER_SUSPENDED`, "terms of use"), the script prints it and exits with status 3. It retries nothing
  and tries nothing else. Do not switch project, account, region or provider to get around such a reply.
- **Uncommitted changes are refused**, because the image tag is the commit (`ALLOW_DIRTY=1` overrides).
- **gcloud never prompts** (`CLOUDSDK_CORE_DISABLE_PROMPTS=1`): it cannot offer to enable an API by itself.
- **"Not there" is an answer; no answer is not.** Whether the cluster or the state bucket exists has three
  outcomes: yes, Google says no, and no answer at all (a login that ran out, no network). On the third the
  script stops. `destroy` would otherwise delete the cluster without first removing the namespace, which
  leaves the load balancer and its charge behind, and `plan` would show an existing deployment as a first one.
- **The page is its own image.** The cluster runs `fomo/frontend-k8s`, built to call `/api` on its own
  address. `fomo/frontend` is what `scripts/deploy_cloudrun.sh` pushes, with the Cloud Run API's address
  inside; under one name, a commit deployed both ways would put that page on the cluster.

Redeploying after a change is the same command. A rollback is `TAG=<earlier commit> scripts/deploy_gke.sh rollout`
(the images of that commit are still in the repository), or `kubectl rollout undo deployment/<name> -n fomo`.

## 5. Infrastructure as code

[`infra/`](../infra/) is a Pulumi program in Python. `deploy` runs `pulumi up`; nothing in it is run by hand.

**Autopilot or Standard?**

| | GKE Autopilot (chosen) | GKE Standard |
|---|---|---|
| What is paid for | what the pods request: about 2.5 vCPU and 8.5 GiB | whole nodes: two `e2-standard-4` to fit the same pods with room for a rollout |
| To configure | one cluster resource | cluster, node pool, machine type, autoscaling, node identity |
| Workload Identity, network policy | on by default | to switch on |
| Limits that matter here | 10 GiB of ephemeral storage per pod (the index needs about 6), limits equal requests, no privileged pods (none needed) | none |
| Start of a new pod | may wait a minute or two for a node | immediate while a node has room |
| Runs for | a few days, until grading ends | the same |

For three small services that run for days, not months, and one person operating them, Autopilot removes the
node pool as a thing to size, pay for and get wrong. The region is `us-east1` because the image repository
and the bucket with the 716 MB index are there.

**State.** Pulumi's state lives in a bucket of the project, `gs://ac215-508704-pulumi-state` (private,
versioned), which the first `deploy` creates. No Pulumi Cloud account or paid plan is involved. The stack
stores no secret, so its passphrase is empty. The deploy script always uses that bucket and that passphrase,
whatever `PULUMI_BACKEND_URL` or passphrase your own shell exports; by hand, set `PULUMI_BACKEND_URL` to the
bucket ([`infra/README.md`](../infra/README.md)).

**What it never owns.** The data bucket, the image repository and its images, the Cloud Run services, the
tuned model and the training pipeline's resources are not declared, so `pulumi destroy` cannot delete them.
The program adds members to two existing access lists and removes exactly those members again.

## 6. Identities and permissions

No key file exists for any of these. Pods get short-lived tokens through Workload Identity Federation for
GKE; GitHub Actions gets one through Workload Identity Federation for its OIDC token.

| Identity | Who uses it | May do | And nothing else, in particular |
|---|---|---|---|
| `fomo-gke-nodes` | the cluster's nodes | write logs and metrics (`roles/container.defaultNodeServiceAccount`), pull images of repository `fomo` | not the project-wide editor role the default compute account has |
| `fomo-gke-agent` | pod `agent-api` (Kubernetes service account `fomo/agent-api`) | read objects of the data bucket | **no Vertex AI** unless `vertexAccess: "true"` in `infra/Pulumi.gke.yaml`; never write to the bucket |
| `fomo-gke-rag` | pod `rag-api` (`fomo/rag-api`) | read objects of the data bucket | no Vertex AI, no writes |
| `fomo-gke-deployer` | the deploy workflow, from this repository's `main` only | push images to `fomo`, change Kubernetes objects, read the data bucket | cannot create or delete clusters, service accounts or role bindings |
| (none) | pod `frontend` | talks to `agent-api` only | no Google identity at all |

A person who runs `deploy` creates a cluster, service accounts and role bindings, so that person needs
rights of that size. Today all five members are project owners, which is more than needed; the smallest set
for `deploy` would be `roles/container.admin`, `roles/iam.serviceAccountAdmin`,
`roles/resourcemanager.projectIamAdmin`, `roles/iam.workloadIdentityPoolAdmin`,
`roles/serviceusage.serviceUsageAdmin`, `roles/artifactregistry.admin` (for the repository's access list),
`roles/storage.admin` (state bucket and the data bucket's access list) and `roles/cloudbuild.builds.editor`.
No IAM of the project was changed by this work.

Found in the project and left as they are, because they belong to earlier milestones and to the team to
decide: the default compute service account is a project editor; `llm-service-account` still has a key from
September; Data Access audit logs are off.

## 7. Which model answers

`agent-api` reads `FOMO_LLM` from the ConfigMap `agent-llm`. On GKE that ConfigMap is not a file of the
repository: `deploy` creates it with `fake` when the cluster has none and never touches it again.

```bash
scripts/deploy_gke.sh llm           # show the setting, and whether the agent's identity may call Vertex AI
scripts/deploy_gke.sh llm fake      # the offline fake LLM, at once: this is the switch that stops every model call
```

`llm fake` stops first and starts second: it sets the ConfigMap, takes `agent-api` to zero replicas, deletes
the running pod without waiting for a graceful end, checks that none is left, and only then starts a pod with
the new setting. Model calls end within seconds. Until the new pod has downloaded its data (a few minutes) the
page answers every question with an error; that is the price of not leaving the old pod in service, which a
rolling restart would do. (The local cluster cannot show this command, because its overlay is fixed to the
fake LLM; it has only been run against stand-ins of `kubectl`.)

**Conditions for the real model.** All three must hold before anyone runs `llm vertex`, and the command prints
them before it asks for its confirmation:

1. Google's answer about the project is known, and the team has agreed to go on.
2. **`agent-api` stops calling the model by itself after a policy refusal (403).** This is not on `main` yet
   and belongs to Nick ([section 14](#14-open-safety-items)): today a refused call is not repeated within one
   question, but the next question calls the model again, and only a person running `llm fake` ends it. The
   Kubernetes layer does not replace this; it only makes the manual stop fast.
3. The person at the keyboard is the team's model owner (Nick), who also asks the one live question by hand.

Switching the real model on then takes two deliberate actions, in this order:

1. **Give the identity access**: set `fomosavior-gke:vertexAccess` to `"true"` in
   [`infra/Pulumi.gke.yaml`](../infra/Pulumi.gke.yaml) in a reviewed commit, then `scripts/deploy_gke.sh deploy`.
   Until then `agent-api`'s identity cannot call Vertex AI whatever the pod is told.
2. **Switch the app**: `scripts/deploy_gke.sh llm vertex`. It refuses if step 1 was not done, shows the request
   limits in force in the running pod, and asks for the word `real-model`.

After the switch the script asks the model nothing. The one live check is a single question typed into the
page. The scaling demonstration and every automated check stay on `/healthz` and `/api/health`, which make
no model call. Neither a redeployment nor the deploy workflow changes the setting, so `llm fake` stays in
force until someone runs `llm vertex` again.

## 8. CI and continuous deployment

```mermaid
flowchart LR
    pr["Pull request<br/>or push to main"] --> tests
    subgraph tests["workflow: tests (.github/workflows/test.yml)"]
        direction TB
        t1["lint: ruff over src and infra"]
        t2["test: corpus, rag, agent, training<br/>unit tests, coverage at least 70%"]
        t3["frontend: ESLint, Vitest, build"]
        t4["compose: stack definition, image builds"]
        t5["e2e, e2e-retrieval: browser and API<br/>through the compose stacks"]
        t6["infra: Pulumi program, manifests,<br/>deploy script against stand-ins"]
        t7["kubernetes: the app on a kind cluster,<br/>API checks, browser tests, scaling"]
    end
    tests -->|"failed"| stop(["nothing is deployed"])
    tests -->|"passed, push to main"| gate{"GKE_DEPLOY_ENABLED<br/>is true?"}
    gate -->|"no (today)"| skipped(["deploy job skipped"])
    gate -->|"yes"| cd
    subgraph cd["workflow: deploy (.github/workflows/deploy.yml)"]
        direction TB
        d1["sign in with GitHub's OIDC token<br/>(no key)"]
        d2["build and push 3 images : commit"]
        d3["scripts/deploy_gke.sh rollout:<br/>apply, wait, verify"]
        d1 --> d2 --> d3
    end
    d3 -->|"a rollout does not finish"| undo(["kubectl rollout undo, job fails"])
    d3 -->|"verified"| live(["new version serves"])
```

| Milestone 5 asks for | Where |
|---|---|
| unit tests across every container | job `test` (four Python services) and job `frontend` (Vitest) |
| integration tests across the exposed API on every pull request | jobs `e2e` and `e2e-retrieval` (docker compose) and job `kubernetes` (the same API through the cluster's public entry) |
| deployment to the Kubernetes cluster on a merge to `main` | workflow `deploy`, after `tests` succeeded for that push |
| at least 70% line coverage | `--cov-fail-under=70` in job `test`; measured values and what is not covered: [`testing.md`](testing.md) |

No job of either workflow can reach a model or a cloud project by accident: `tests` runs with
`FOMO_LLM=fake` and a credentials path that does not exist, and has no credentials to begin with.

**Switching the deploy workflow on** (it is off; merging it triggers nothing):

1. `scripts/deploy_gke.sh deploy` once, by a person. It creates the cluster and, with it, the identity the
   workflow signs in as.
2. In the repository's settings, under Secrets and variables, Actions, Variables, add three variables (they
   are identifiers, not secrets): `GCP_WORKLOAD_IDENTITY_PROVIDER` and `GCP_DEPLOY_SERVICE_ACCOUNT` with the
   values `pulumi stack output workloadIdentityProvider` and `deployServiceAccount` print, and
   `GKE_DEPLOY_ENABLED` = `true`.
3. Optionally add required reviewers to the environment `gke` (Settings, Environments), so that a rollout
   waits for a person.

To switch it off again, set `GKE_DEPLOY_ENABLED` to anything else. Google accepts the workflow's token only
from this repository and only for `refs/heads/main`; a pull request, a fork or another branch is refused
before any role is looked at.

**Where this stands since the deployment of 2026-12-12.** Step 1 is done. The two identifiers of step 2 exist
(read back from Google, not only from the program):

| Repository variable | Value |
|---|---|
| `GCP_WORKLOAD_IDENTITY_PROVIDER` | `projects/122036269617/locations/global/workloadIdentityPools/fomo-github-90233811/providers/github` |
| `GCP_DEPLOY_SERVICE_ACCOUNT` | `fomo-gke-deployer@ac215-508704.iam.gserviceaccount.com` |
| `GKE_DEPLOY_ENABLED` | not set: the workflow stays off until the team decides |

The provider's condition is the repository and `refs/heads/main`, as declared; the deployer may write images,
change workloads in the cluster and read the data bucket, and none of the four service accounts has a key.
What is still unproven is the sign-in itself: no workflow run has used it, so the first run after the switch
is the test, and it should be watched.

Two things to know once it is on. A commit is rolled out only while it is still the newest of `main`: a
`tests` run that finishes late, or is run again later, does not take the cluster back to its old commit.
And after a `destroy` followed by a new `deploy`, `GCP_WORKLOAD_IDENTITY_PROVIDER` has a new value and must
be set again: the pool is `fomo-github-<8 digits>` with new digits each time, because Google keeps a deleted
pool's id for 30 days and refuses to create another pool with it meanwhile.

## 9. Scaling

The frontend is stateless, so it is the Deployment to scale. `agent-api` stays at one replica on purpose
(conversation memory and the request limits live in its process; two replicas would split conversations and
double the limits).

```bash
kubectl get deployment frontend -n fomo
kubectl get pods -n fomo -l app=frontend -o wide
kubectl scale deployment/frontend -n fomo --replicas 4
kubectl rollout status deployment/frontend -n fomo
kubectl get pods -n fomo -l app=frontend -o wide
kubectl scale deployment/frontend -n fomo --replicas 2
kubectl rollout status deployment/frontend -n fomo
```

`scripts/deploy_gke.sh scale-demo` runs exactly these around a background load of `GET /healthz` and prints
each step with a timestamp and the replies by status. The load is answered by nginx; it never reaches the
API, so it cannot cause a model call.

```mermaid
sequenceDiagram
    participant O as Operator
    participant K as Kubernetes
    participant F as frontend pods
    participant L as Load (GET /healthz)
    L->>F: requests, one after another
    O->>K: kubectl scale deployment/frontend --replicas N+2
    K->>F: start 2 pods, wait until ready
    Note over F: N+2 pods share the requests
    O->>K: kubectl scale deployment/frontend --replicas N
    K->>F: stop 2 pods (they leave the Service first, then exit)
    L-->>O: replies by status: all 200
```

**Local cluster (done, 2026-12-12 05:04 UTC).** 1 -> 3 -> 1 replicas; 300 of 300 requests answered with 200
while the pods came and went. Full output: [`ms5_evidence/local_scale_demo.txt`](ms5_evidence/local_scale_demo.txt).

**GKE (done, 2026-12-12 08:43 UTC).** 2 -> 4 -> 2 replicas on the Autopilot cluster. The two new pods were
ready about 20 seconds after the command, one of them on a node Autopilot added for it; 753 of 753 requests
through the load balancer were answered with 200 while the pods came and went. Full output:
[`ms5_evidence/gke_scale_demo.txt`](ms5_evidence/gke_scale_demo.txt). A screenshot of the console's
Workloads page during a run is still to be taken for the video.

One thing differs on GKE, and that run is what shows it holds. A pod that is told to stop still receives new
connections for as long as the load balancer has not seen its node fail the health check: about 24 seconds
for the kind of load balancer this Service gets before GKE 1.37 (3 checks, 8 seconds apart; the numbers are
from GKE's open-source controllers, Google's documentation gives none). A frontend pod on GKE therefore keeps
serving for 30 seconds after it was told to stop
([`frontend-drain.yaml`](../k8s/overlays/gke/frontend-drain.yaml)), and `scale-demo` keeps its requests
running until the pods that leave are gone, so a dropped request would show up in its count.

## 10. What was tested where

A passing fake-LLM test says nothing about Gemini's answers, and a passing local cluster says nothing about
GKE's load balancer. The levels are kept apart:

| Level | What it proves | State |
|---|---|---|
| Unit | functions and modules of each service | run; numbers in [`testing.md`](testing.md) |
| Integration | services together through their HTTP APIs (docker compose, fake LLM) | run in CI (`e2e`, `e2e-retrieval`) |
| Infrastructure | the Pulumi program (mocks; one `pulumi preview` with the network closed and one with the project's credentials against an empty state), the manifests, the workflows, the deploy script against stand-ins | run: 183 tests |
| System, local Kubernetes | the manifests on a real cluster: page, proxy, API, retrieval, limits, network policies, scaling, rollouts, failures, browser tests | run on kind ([evidence](ms5_evidence/)), and in CI on every pull request and every push to `main` (job `kubernetes`) |
| GKE | Autopilot scheduling, Workload Identity, the downloads from the bucket, the load balancer and its address | **run on 2026-12-12** ([evidence](ms5_evidence/)): `deploy`, `verify`, `scale-demo`, and by hand the network policies, the pods' identities, the proxy's routes and the request limit. Not run there: `rollout`, `llm`, `restart`, `destroy`, the failure drills, the browser tests |
| Real model | Gemini's answers, latency, refusals | **not run** on Kubernetes, by decision; one question by hand after the switch |
| Benchmark and fine-tuning | scores, tuned model | **not run** in this milestone; the results of Milestones 3 and 4 stand |

What the first GKE deployment showed (2026-12-12), against what this page expected of it:

- **Nothing was refused.** Pulumi created its 22 resources in 4 minutes 52 seconds (the cluster in 248
  seconds); the whole `deploy`, from nothing to a verified app, took 12 minutes.
- **The address quota was no problem.** Autopilot ran the four pods on two nodes, and 2 of the region's 8
  external addresses were in use afterwards. The nodes do not appear in `gcloud compute instances list`.
- **Workload Identity works with pods that mount no Kubernetes token.** `agent-api` and `rag-api` downloaded
  their files with their own Google identities; the frontend has none
  ([`gke_safety.txt`](ms5_evidence/gke_safety.txt)).
- **The data arrived quickly.** All three Deployments were ready within three minutes of the manifests being
  applied, the 716 MB index included: 139,307 of 139,307 chunks ([`gke_data.txt`](ms5_evidence/gke_data.txt)).
- **30 seconds are enough for a frontend pod to leave the load balancer**: no request was dropped while two
  pods left ([section 9](#9-scaling)).
- **Not expected: more APIs than the three we enable.** Enabling the Kubernetes Engine API made Google enable
  eight more as its dependencies, and add four of its own service agents to the project's roles
  ([`gke_resources.txt`](ms5_evidence/gke_resources.txt)). None costs anything by itself; `destroy` leaves
  APIs enabled.
- **Not expected: a message in `rag-api`'s log.** The embedding library prints
  `pthread_setaffinity_np failed` for its threads on Autopilot, at start and at the first query. Retrieval
  works (the first query took 0.6 s). Setting the library's thread count would silence it (owner: retrieval).

## 11. Cost

An estimate, not a quote. The unit prices are the `us-east1` rows of Google's own pricing pages as they stood
on 2026-12-11: [GKE](https://cloud.google.com/kubernetes-engine/pricing),
[VPC network](https://cloud.google.com/vpc/network-pricing) and
[Observability](https://cloud.google.com/products/observability/pricing). (The pages are drawn by a script in
the browser, so the tables were read from the pages' HTML.) What the billing account still has in credits is
visible only to its owner, in the console under Billing, Credits.

| Item | Unit price | What this deployment uses | Per day |
|---|---|---|---|
| Cluster management fee | $0.10 per cluster per hour. A credit of $74.40 a month per billing account covers one Autopilot or zonal cluster, if that account does not already use it for another | 1 cluster | $2.40, or $0 with the credit |
| Pods, CPU (Autopilot bills what pods request) | $0.0445 per vCPU-hour | 2.5 vCPU: frontend 2 x 0.25, agent-api 1, rag-api 1 | $2.67 |
| Pods, memory | $0.0049225 per GiB-hour | 8.5 GiB: frontend 2 x 0.25, agent-api 4, rag-api 4 | $1.00 |
| Pods, ephemeral storage | $0.0001389 per GiB-hour | 12 GiB: agent-api 4, rag-api 6, and Autopilot's default of 1 for each frontend pod | $0.04 |
| Load balancer | $0.025 per hour for the first five forwarding rules; $0.008 per GiB of data in each direction | 1 rule, far less than 1 GiB | $0.60 |
| The load balancer's public IPv4 address | no charge for an address attached to a forwarding rule | 1 | $0 |
| Traffic to the internet | the first GiB a month is free, then $0.12 per GiB (Premium tier, to North America and Europe) | a page of a few hundred kB and short JSON answers | $0 |
| Logs | the first 50 GiB per project per month are free, then $0.50 per GiB; the cluster's logs count | megabytes | $0 |
| The nodes' own public addresses | **not verified.** The GKE page says that under Autopilot "the underlying node size or quantity doesn't matter for billing", but no sentence says the nodes' addresses are free. Billed like a VM's they would be $0.005 per hour each | 2 nodes on 2026-12-12 (the estimate before the deployment assumed 4 to 6) | $0, or $0.24 |
| Images, builds, the state bucket | not read again for this estimate | three images per deployed commit (0.5 GB compressed), three builds of about a minute each | cents |
| **Total** | | | **$6.71 a day at list price; $4.31 if the credit covers the fee; $6.95 if the two nodes' addresses are billed** |

**Checked against the running cluster (2026-12-12).** The pods request exactly what the table assumes: 2.5
vCPU, 8.5 GiB of memory and 12 GiB of ephemeral storage ([`gke_workloads.txt`](ms5_evidence/gke_workloads.txt)).
There is one forwarding rule. Nothing else that bills was created
([`gke_resources.txt`](ms5_evidence/gke_resources.txt)). What Google actually charges is visible only to the
billing account's owner; this page has the inputs, not the invoice.

The cluster was created on December 12 at 08:27 UTC. Torn down on the evening of December 16 it will have
existed for about 4.8 days: **about $21** (the credit covers the fee) **to $33** (list price, node addresses
billed). The estimate before the deployment was $20 to $37. The same cluster forgotten for a month is $130 to
$220, which is the charge to guard against: put the tear-down date in the team's calendar. A budget alert
tells you after the fact; it does not stop anything.

Two things that are easy to miss. A pod that cannot start (`ImagePullBackOff`, `CrashLoopBackOff`) is billed
like one that runs, so a broken deployment is not a free one. And the project already pays for leftovers of
Milestone 2 that this deployment neither uses nor touches (read on 2026-12-12): two stopped VMs, `fomo-ms2`
and `fomo-frontend`, whose disks (30 and 50 GB) are billed while they exist, and the reserved address
`fomo-frontend-ip` of the stopped one. Whether to delete them is the team's decision.

Not in the table: a real model. Its cost is bounded by the request limits (200 questions a day, 2 to 4
calls each), and it is off until someone switches it on.

## 12. Clean-up

```bash
scripts/deploy_gke.sh destroy      # or scripts/destroy_gke.sh
```

It names the project, the Pulumi stack and everything that will go, and asks for the word `destroy-fomo`.
Then it deletes the namespace (which releases the load balancer) and runs `pulumi destroy`: the cluster, the
four service accounts, their role bindings and the GitHub pool (Google keeps the deleted pool for 30 days,
at no cost; the next `deploy` creates one with another id). It leaves the data bucket, the images, the
Cloud Run services, the tuned model, the enabled APIs and the state bucket, and prints the three things you
may want to remove by hand afterwards.

The local cluster: `scripts/k8s_local.sh down`.

## 13. The old Cloud Run services

The three Cloud Run services of Milestones 3 and 4 are still there and still public (read on 2026-12-12
03:01 UTC: `fomo-agent-api`, `fomo-frontend` and `fomo-rag-api` all allow `allUsers`; their revisions are
those of November 21 and November 6). `fomo-agent-api` runs with `FOMO_LLM=vertex`, without the request
limits that were merged on December 11. Whoever has the URL can make it call Gemini, whether or not we use
it. They must not be the showcase address, and they are not redeployed by anything in this milestone.

Closing them is reversible and is the team's decision. Nothing below was run.

```bash
# stop taking requests from the internet, keep the service and its revisions (evidence of Milestones 3 and 4)
gcloud run services remove-iam-policy-binding fomo-agent-api --region us-east1 --project ac215-508704 \
  --member allUsers --role roles/run.invoker
gcloud run services remove-iam-policy-binding fomo-rag-api --region us-east1 --project ac215-508704 \
  --member allUsers --role roles/run.invoker
gcloud run services remove-iam-policy-binding fomo-frontend --region us-east1 --project ac215-508704 \
  --member allUsers --role roles/run.invoker

# to open one again
gcloud run services add-iam-policy-binding fomo-agent-api --region us-east1 --project ac215-508704 \
  --member allUsers --role roles/run.invoker
```

The first command alone closes the path to the model; the page on Cloud Run then shows an error for every
question. `scripts/deploy_gke.sh check` reports the services that are still public every time it runs.

## 14. Open safety items

What this deployment does not solve, with the place in the code and who owns it. None of these is hidden by
the Kubernetes layer; some are narrowed by it.

| Item | Where | Owner | What Kubernetes adds |
|---|---|---|---|
| **Required before the real model is switched on** ([section 7](#7-which-model-answers), condition 2): no stop after a refused model call in the serving path. A 403 is not retried within one question (`RETRY_CODES` in [`llm.py`](../src/agent/agent/llm.py)), but the next question calls the model again; the circuit breaker ([`circuit.py`](../src/agent/agent/circuit.py)) wraps `agent evaluate` only | `src/agent/agent/workflow.py`, `api.py` | Nick | `scripts/deploy_gke.sh llm fake` stops all calls within seconds, but only when a person runs it; `llm vertex` names this condition before it asks for confirmation |
| The request limits count questions per process and reset when the pod restarts; the daily cap therefore restarts with every rollout of `agent-api` | [`ratelimit.py`](../src/agent/agent/ratelimit.py) | Monica | one replica, and the limits are always on |
| No sign-in. Anyone with the address can ask up to the limits | `src/agent/agent/api.py`, frontend | Nick, Ivy | only three API requests are reachable; a made-up `X-Forwarded-For` does not reset the per-client limit |
| The vector index was built from scraped READMEs, release notes and HN stories and was never reviewed as a whole; the content filter works on retrieved passages at question time | `src/agent/agent/content_filter.py`, `src/rag` | Monica | none |
| The OpenAI-compatible provider has no limit of its own beyond the request limits | `src/agent/agent/llm.py` | Nick | not selectable through the deploy script |
| The old Cloud Run services | [section 13](#13-the-old-cloud-run-services) | team | none |
| A kill switch, a persistent stop marker, API keys and a final payload check were written after Milestone 4 and never merged (they predate the December 4 changes to `main`) | not in this repository's history | Zun, Nick | the ConfigMap switch and the IAM setting above cover the "off" case only |
