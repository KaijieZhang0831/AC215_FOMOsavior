# Deployment on Kubernetes (Milestone 5)

How FOMOsavior runs on Kubernetes: on a cluster on your own machine, and on Google Kubernetes Engine (GKE) in
the team's Google Cloud project `ac215-508704`. What the Kubernetes objects are is in
[`k8s/README.md`](../k8s/README.md); what Google Cloud resources are created is in
[`infra/README.md`](../infra/README.md). This page is the guide to running it.

> **Where things stand (2026-12-15, final).**
>
> | | State |
> |---|---|
> | Manifests, scripts, Pulumi program, CI and CD workflows | written; on `main` |
> | Local Kubernetes (kind) | **verified**: every check, scaling, failure drills, browser tests ([evidence](ms5_evidence/)) |
> | CI on GitHub | **passes**: runs 112 to 117 on 2026-12-12 (the last for commit `40ea66a`), all eleven jobs each, among them the app on a kind cluster inside the runner, and run 145 for the final `main` (`a6be493`). Run 111, the first, failed one check; [`testing.md`](testing.md#results) says why |
> | GKE | **deployed and verified on 2026-12-12** (code of commit `c1bb58f`): Autopilot cluster `fomo` in `us-east1`, Kubernetes 1.36.6, created by one run of `scripts/deploy_gke.sh deploy` in 12 minutes. Three Deployments ready, the real data and the whole vector index loaded, 9 of 9 checks, scaling 2 -> 4 -> 2 with 753 of 753 requests answered ([evidence](ms5_evidence/)). **Runs `a6be493` since 2026-12-15** (`deploy` run 24, 9 of 9 checks, [record](ms5_evidence/gke_final_rollout.txt), [screenshots](ms5_evidence/README.md#screenshots-of-the-final-deployment-2026-12-15)), with data release `v3-20261213-d8896748` since 2026-12-14 |
> | Continuous deployment | **on from 2026-12-12 09:38 UTC to 2026-12-14 01:52 UTC, frozen since.** While it was on it was seen to work: by 10:36 UTC three pushes to `main` had been rolled out to the cluster with no person in between (`deploy` runs 5, 7 and 8: sign-in without a key, three images, rolling update, 11 of 11 checks, about ten minutes from push to verified app). After each, the pods ran the digests the job had pushed, and the address did not change. Measured from outside during the first two rolling updates: every request was answered. Not measured: the half hour after the third, in which the cluster's autoscaler deleted and restarted `agent-api` three times; `agent-api` and `rag-api` have disruption budgets since, which the autoscaler was seen to respect ([section 10](#10-what-was-tested-where)). Eight pushes were rolled out that way by 2026-12-13. Since the freeze (`GKE_DEPLOY_ENABLED=false`) a push is tested and its deploy run is skipped; the rollouts since were started by hand (runs 19, 21 and 24), each with the switch on for about ten seconds ([section 8](#8-ci-and-continuous-deployment)) |
> | A real model on Kubernetes | **on since 2026-12-13**, for the showcase: `gemini-3.8-flash` on Vertex AI (pull request 32 gave `agent-api`'s identity access, `vertexAccess: "true"`; the cluster's setting `agent-llm` is `vertex`). The request limits hold, and after a policy `403` the serving path stops calling the model (`model_stopped` in `/api/health`). Until then the cluster answered with the offline fake LLM, which is what the evidence of 2026-12-12 shows |
>
> Where this page says "on GKE", it was seen on that cluster on 2026-12-12 unless it says otherwise. `rollout`
> has run there through the deploy workflow only; `llm` ran there on 2026-12-14 (`fake` before the data release
> was switched, `vertex` again after it). Not run against it yet: `restart`, `destroy`, and the way back after a
> failed rollout. **While `GKE_DEPLOY_ENABLED` is `true`, every push to `main` changes the public app.** The cluster costs money while it exists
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
            llm[("ConfigMap agent-llm<br/>FOMO_LLM: vertex since 2026-12-13")]
        end
        ar[("Artifact Registry<br/>fomo/agent, rag, frontend-k8s : git commit")]
        gcs[("Cloud Storage fomosavior-dvc-508704<br/>serving/ data versions, rag/ vector index")]
        vertex["Vertex AI, gemini-3.8-flash<br/>switched on since 2026-12-13"]
    end
    user -->|"http"| lb --> fe
    fe -->|"POST /api/ask, DELETE /api/sessions, GET /api/health"| agent
    agent -->|"POST /retrieve"| rag
    llm -.->|"env"| agent
    ar -.->|"image pull, node service account"| gke
    gcs -.->|"download at pod start, Workload Identity"| agent
    gcs -.->|"download at pod start, Workload Identity"| rag
    agent -.->|"generateContent, Workload Identity; off by default, on here since 2026-12-13"| vertex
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
| `rollout` | yes: images and Kubernetes objects only | what the deploy workflow runs; needs the cluster. By 10:36 UTC on 2026-12-12 the workflow had run it four times: three times after a push (3 to 4 minutes each, half of it building the images) and once by hand, when it found nothing to build ([first](ms5_evidence/cd_first_run.txt), [third](ms5_evidence/cd_third_run.txt)) |
| `verify`, `status`, `url` | no | the checks a deployment ends with (11 while the fake LLM answers); `verify` asks one question only then, and none of a real model |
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
- **An image tag is the commit it was built from.** A tag that exists is never built again, so `deploy` and
  `rollout` both refuse a checkout with uncommitted changes (`ALLOW_DIRTY=1` overrides), and no image is
  built for a `TAG` that is not the commit checked out.
- **gcloud never prompts** (`CLOUDSDK_CORE_DISABLE_PROMPTS=1`): it cannot offer to enable an API by itself.
- **"Not there" is an answer; no answer is not.** Whether the cluster or the state bucket exists has three
  outcomes: yes, Google says no, and no answer at all (a login that ran out, no network). On the third the
  script stops. `destroy` would otherwise delete the cluster without first removing the namespace, which
  leaves the load balancer and its charge behind, and `plan` would show an existing deployment as a first one.
- **The page is its own image.** The cluster runs `fomo/frontend-k8s`, built to call `/api` on its own
  address. `fomo/frontend` is what `scripts/deploy_cloudrun.sh` pushes, with the Cloud Run API's address
  inside; under one name, a commit deployed both ways would put that page on the cluster.

Redeploying after a change is the same command. A rollback is `TAG=<earlier commit> scripts/deploy_gke.sh rollout`
(the images of that commit are still in the repository; if they are not, the command stops instead of building
them from another commit), or `kubectl rollout undo deployment/<name> -n fomo`. With the deploy workflow on,
the next push to `main` rolls out its own commit again: [section 8](#when-a-rollout-fails) has the order.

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
fake LLM. On GKE it ran once, on 2026-12-14 at 09:21 UTC, before the data release was switched; `llm vertex`
followed at 09:40 UTC.)

**Conditions for the real model.** All three must hold before anyone runs `llm vertex`, and the command prints
them before it asks for its confirmation:

1. Google's answer about the project is known, and the team has agreed to go on.
2. **`agent-api` stops calling the model by itself after a policy refusal (403).** Done in
   [`api.py`](../src/agent/agent/api.py) (owner: Nick): every model call of the pod goes through one circuit
   breaker ([`circuit.py`](../src/agent/agent/circuit.py)); the first 403, whether a policy restriction or a
   missing permission, opens it, and from then on every question is answered with an error and calls no
   model. `/api/health` still answers 200 and shows the stop in `model_stopped`, so the liveness probe does
   not restart the pod. A 429 or 5xx does not open it. The stop lives in the process: a restart of the pod
   (a rollout, an eviction) allows one more try, which a 403 stops again; `llm fake` ends the calls for good.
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
    hand["Run workflow, by hand<br/>(the head of main)"] --> gate
    gate -->|"no"| skipped(["deploy job skipped"])
    gate -->|"yes"| fresh{"tests passed for this commit,<br/>and it is still the newest of main?"}
    fresh -->|"no"| kept(["nothing is rolled out"])
    fresh -->|"yes"| cd
    subgraph cd["workflow: deploy (.github/workflows/deploy.yml)"]
        direction TB
        d1["sign in with GitHub's OIDC token<br/>(no key)"]
        d2["build and push 3 images : commit"]
        d3["scripts/deploy_gke.sh rollout:<br/>apply, wait, verify"]
        d1 --> d2 --> d3
    end
    d3 -->|"a rollout does not finish"| undo(["kubectl rollout undo, job fails"])
    d3 -->|"a check fails"| red(["job fails, the new version<br/>keeps serving: a person decides"])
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

**The switch.** The deploy job runs only while the repository variable `GKE_DEPLOY_ENABLED` is `true`, also
when it is started by hand. It was from 2026-12-12 09:38 UTC to 2026-12-14 01:52:23 UTC; since then it is
`false`, and each of the three rollouts since (runs 19, 21 and 24) was started by hand with the variable set to
`true` for about ten seconds and back to `false` as soon as the job had started. The Actions page shows it: every
`deploy` run started by a finished `tests` run is skipped, and runs 21 and 24 were run by hand
([screenshot](ms5_evidence/github_actions_history.png); run 24's page with the job's summary of the cluster:
[screenshot](ms5_evidence/github_deploy_run_24.png)). Three variables, identifiers and not secrets (Settings, Secrets and
variables, Actions, Variables; write access to the repository is enough to set them through GitHub's API):

| Repository variable | Value |
|---|---|
| `GCP_WORKLOAD_IDENTITY_PROVIDER` | `projects/122036269617/locations/global/workloadIdentityPools/fomo-github-90233811/providers/github` |
| `GCP_DEPLOY_SERVICE_ACCOUNT` | `fomo-gke-deployer@ac215-508704.iam.gserviceaccount.com` |
| `GKE_DEPLOY_ENABLED` | `false` since 2026-12-14 01:52:23 UTC (`true` while continuous deployment is on) |

The first two are what `pulumi stack output workloadIdentityProvider` and `deployServiceAccount` print; both
were read back from Google before they were set. **To switch it off, set `GKE_DEPLOY_ENABLED` to `false`**:
from then on every run is skipped and the cluster keeps what it runs. Do that before the showcase if anyone
may push to `main` meanwhile, because a rollout replaces `agent-api`, which forgets the conversations in
progress and starts its request counters again.

**What a run does**, as run 5 did for commit `54d2376` in 4 minutes 7 seconds
([`cd_first_run.txt`](ms5_evidence/cd_first_run.txt)):

1. It checks out the commit of the `tests` run that passed, and goes on only if that commit is still the
   newest of `main`. A `tests` run that finishes late, or is run again later, does not take the cluster back.
2. It signs in to Google with the OIDC token GitHub gives this one job. No key is stored anywhere. Google
   accepts the token only from this repository and only for `refs/heads/main`; a pull request, a fork or
   another branch is refused before any role is looked at. The identity it gets, `fomo-gke-deployer`, may
   push images, change Kubernetes objects and read the data bucket. It cannot create or delete a cluster,
   change IAM, or call a model.
3. It runs `scripts/deploy_gke.sh rollout`, the command a person would run: the read-only check, three images
   built on the runner with docker and pushed with the commit as their tag (Cloud Build is not involved), the
   manifests applied to the cluster and namespace that exist, a wait for the rolling update of every
   Deployment, and the checks of `verify`. It never runs Pulumi and never touches the model setting.
4. It writes what is running to the run's summary page.

Started by hand (Actions, deploy, Run workflow), the same job rolls out the head of `main`, after it has
asked GitHub whether the `tests` workflow passed for that commit. Without a passed run it stops before it
signs in.

**What was seen on 2026-12-12**, all of it with the fake LLM:

| | Result |
|---|---|
| First automatic rollout: push of `54d2376` at 09:38:40 UTC, `tests` run 115 (11 of 11 jobs, 6 min 5 s), `deploy` run 5 | the sign-in worked at the first try; three images built and pushed in 97 s, the rolling update of the three Deployments in 79 s, 11 of 11 checks. 4 min 7 s for the job, 10 min 21 s from the push to the verified app ([`cd_first_run.txt`](ms5_evidence/cd_first_run.txt)) |
| Second: push of `bf2cd05` at 10:02:37, `tests` run 116, `deploy` run 7 | the same in 4 min 8 s ([`cd_second_run.txt`](ms5_evidence/cd_second_run.txt)) |
| Third: push of `40ea66a` at 10:24:57 (this page and the evidence of the first two), `tests` run 117, `deploy` run 8 | the same in 4 min 48 s; the rolling update ran from 10:33:48 to 10:35:29 ([`cd_third_run.txt`](ms5_evidence/cd_third_run.txt)) |
| Do the pods run what the job pushed? | yes, after each of the three runs: for each of the three images, the digest docker printed in the job, the digest the repository holds for the tag, and the digest in the running pods are the same ([`cd_cluster.txt`](ms5_evidence/cd_cluster.txt) for runs 5 and 7, [`cd_third_run.txt`](ms5_evidence/cd_third_run.txt) for run 8) |
| Did the app stay reachable during a rolling update? | measured for the first two: a laptop outside asked `/healthz` and `/api/health` about every 1.4 s, and 355 of 355 and 469 of 469 were answered with 200 around runs 5 and 7, 58 and 59 of them during the rolling updates themselves. Run 8 was not watched from outside |
| And in the half hour after one? | **not for `agent-api`, after run 8.** Between 11 and 24 minutes after that rolling update the cluster's autoscaler removed three nodes one after another and deleted the `agent-api` pod with each. That is known from the cluster's events and logs; no probe was running from outside in those minutes, so no failed request was measured ([section 10](#10-what-was-tested-where)). The probes of runs 5 and 7 had ended 51 and 41 seconds after their rolling updates: they did not cover that half hour either |
| Did the address change? | no. The frontend Service was `unchanged` in every apply, and the address is the one of the first deployment |
| The model setting, the data, the identities | `FOMO_LLM=fake` before and after; the new pods loaded the same data version and all 139,307 chunks; two listings of the project, before the switch and after the second rollout, differ in nothing but the images added to the repository ([`cd_exposure.txt`](ms5_evidence/cd_exposure.txt)) |
| An old run cannot take the cluster back | run 4, which belongs to an older commit (`8449f0f`, the head of `main` before that push), was run again: the guard skipped every step after it, in 7 s, and no image exists for that commit ([`cd_guards.txt`](ms5_evidence/cd_guards.txt)) |
| By hand | run 6: it asked for the tests' result and found run 115, built nothing because the images existed, changed no object, 11 of 11 checks, 83 s |

The first run also showed a fault, and the second run is its fix. The sign-in step writes a file
(`gha-creds-<random>.json`: where to get a token, not a key) into the checkout, so the script saw "uncommitted
changes" on a fresh clone, and only noted them. `rollout` now refuses a checkout with uncommitted changes, as
`deploy` always did, and git ignores that file ([`testing.md`](testing.md#results)).

### When a rollout fails

| Where the job stops | The cluster then | What to do |
|---|---|---|
| the guard, the sign-in, the check, a build or a push | unchanged: nothing was applied | read the job's log; fix and push, or run the job again |
| `kubectl apply` refuses an object | the objects before it are applied, and their Deployments roll on by themselves; the pods of the old version serve until the new ones are ready | `scripts/deploy_gke.sh status`, then forward (a commit that fixes it) or back (below) |
| a Deployment's rollout does not finish in time | the script undoes that Deployment (`kubectl rollout undo`); the others stay on the new image, so the three can be on different commits | the same; the job's log has the pods and their last lines |
| a check of `verify` fails | the new version keeps serving. Nothing is undone, because a check can fail for a reason that is not the new version (its one question is refused with 429 when the request limit is used up) | read which check failed; forward or back |

Back to the last good commit, by hand:

```bash
# 1. stop further automatic rollouts: set the repository variable GKE_DEPLOY_ENABLED to false
# 2. the images of that commit are still in the repository, so this builds nothing and applies them
git checkout <last good commit> && scripts/deploy_gke.sh rollout
#    (from another checkout: TAG=<last good commit> scripts/deploy_gke.sh rollout applies that checkout's
#     manifests with the earlier commit's images)
# 3. fix main, set the variable back to true, push
```

`kubectl rollout undo deployment/<name> -n fomo` does it for one Deployment. This way back has run on the
local cluster (`scripts/k8s_local.sh failures`) and against stand-ins, not on GKE.

### Limits to know

- **While the switch is on, every push to `main` is rolled out, a documentation commit too.** Three images are built for it and all
  pods are replaced. Nothing looks at which files changed.
- **No person in between, and the repository's plan offers none.** `main` is not a protected branch, and the
  environment `gke` (GitHub created it at the first run) has no required reviewers: whoever can push to
  `main` changes the public app about ten minutes later while the switch is on, provided the tests pass. The repository is private
  on GitHub's free plan; asked for its rule sets, GitHub's API answered "Upgrade to GitHub Pro or make this
  repository public to enable this feature". Pull request 29 (the first manifests, since replaced on `main`)
  was closed without a merge on 2026-12-12 for that reason: merged by mistake, it would have been rolled out
  the same way. Its branch is kept.
- **The half hour after a rollout.** After run 8 the autoscaler deleted the `agent-api` pod three times in
  that time ([section 10](#10-what-was-tested-where)). The disruption budgets added since were seen to end
  that for `agent-api` and `rag-api` the same day. The frontend has none, and a node's removal can still
  replace both of its pods at once (seen on 2026-12-14, and on 2026-12-15 a minute after the final rollout,
  during a browser check that did not fail).
- **The rollout of run 8 took two more nodes for a while, and the region's disk quota has room for exactly
  two**: 500 GB in `us-east1`, 100 GB a node, 280 GB in use with the cluster at rest
  ([section 10](#10-what-was-tested-where)).
- **Actions minutes.** On that plan a private repository has a monthly allowance of minutes (2,000 when this
  was written; to be checked on GitHub's pricing page, and only the account's owner sees what is left). A
  push to `main` now uses about 30: 25 for the eleven test jobs, each rounded up to a whole minute, and 5 for
  the rollout. When the allowance is used up, neither workflow starts.
- **A rollout puts the frontend back to the two replicas of the manifest**, whatever `scale` had set.
- **One rollout at a time; a newer one waits.** GitHub keeps one waiting run of the workflow: a third run that
  arrives meanwhile replaces the one that waits. If that third run then rolls out nothing (an old `tests` run
  started again, for example), the commit that waited is not rolled out until the next push or a run by hand.
- **GitHub's list of deployments counts jobs, not rollouts.** The run for `8449f0f` that rolled out nothing
  is in that list all the same. What runs is what `scripts/deploy_gke.sh status` shows.
- **The three actions of the job target Node.js 20**, which GitHub now runs on Node.js 24 with a warning
  (`actions/checkout@v4`, `google-github-actions/auth@v2` and `setup-gcloud@v2`). They work. Moving to
  versions built for Node.js 24 has not been tried here.
- **After a `destroy` and a new `deploy`, `GCP_WORKLOAD_IDENTITY_PROVIDER` has a new value** and must be set
  again: the pool is `fomo-github-<8 digits>` with new digits each time, because Google keeps a deleted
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
[`ms5_evidence/gke_scale_demo.txt`](ms5_evidence/gke_scale_demo.txt). No screenshot was taken during the run;
the console's Workloads page after the final rollout, with the frontend at its usual two replicas, is
[here](ms5_evidence/gke_workloads_console.png).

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
| Infrastructure | the Pulumi program (mocks; one `pulumi preview` with the network closed and one with the project's credentials against an empty state), the manifests, the workflows (their two gates are also executed), the deploy script against stand-ins | run: 201 tests |
| System, local Kubernetes | the manifests on a real cluster: page, proxy, API, retrieval, limits, network policies, scaling, rollouts, failures, browser tests | run on kind ([evidence](ms5_evidence/)), and in CI on every pull request and every push to `main` (job `kubernetes`) |
| GKE | Autopilot scheduling, Workload Identity, the downloads from the bucket, the load balancer and its address | **run on 2026-12-12** ([evidence](ms5_evidence/)): `deploy`, `verify`, `scale-demo`, and by hand the network policies, the pods' identities, the proxy's routes and the request limit. `rollout` ran there through the deploy workflow, `llm` on 2026-12-14. Not run there: `restart`, `destroy`, the failure drills, the browser tests (a read-only browser check of the final pages is in [`gke_final_rollout.txt`](ms5_evidence/gke_final_rollout.txt), and [screenshots](ms5_evidence/README.md#screenshots-of-the-final-deployment-2026-12-15) of the live pages and of the console) |
| Continuous deployment | the whole chain on GitHub and GKE: a push, the tests, the sign-in without a key, the images, the rolling update, the checks | **run on 2026-12-12** ([section 8](#8-ci-and-continuous-deployment)): three pushes rolled out with no person in between (runs 5, 7 and 8), one run by hand (6), one old run that rolled out nothing (4, run again); eight pushes rolled out by 2026-12-13; frozen since 2026-12-14 01:52 UTC, then three runs by hand (19, 21, 24) while every automatic run was skipped (14 to 18, 20, 22, 23, 25, 26; [the Actions page](ms5_evidence/github_actions_history.png)). Not run: a rollout that fails on GKE, and the way back there |
| Real model | Gemini's answers, latency, refusals | **serves the public app since 2026-12-13**; no test or script calls it, by decision. Checked by hand with a few questions, each asked once, after the switch and after the agent's fixed queries ([`src/agent/README.md`](../src/agent/README.md#measured-in-production-2026-12-14)) |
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
- **Seen later the same day: the autoscaler moves pods, and after one rollout it moved `agent-api` three
  times.** Cloud Logging keeps every such event of the day
  ([`cd_third_run.txt`](ms5_evidence/cd_third_run.txt)). The cluster autoscaler removed a node and deleted a
  pod of the app with it ("deleting pod for node scale down") at 09:19:38, 09:31:04, 09:50:55 and 10:40:16
  UTC, one frontend pod each time, and at 10:46:33, 10:57:21 and 10:58:54, the `agent-api` pod and one
  frontend pod each time. `rag-api` was never moved. The three moves of `agent-api` came 11 to 24 minutes
  after the rolling update of run 8. The autoscaler's own log has its decision each time, "removing node",
  for a node that was 91% requested in CPU and 98 to 99% in memory: not an idle one. Each time the pods went
  to a node that had been added 1 to 10 minutes before. That log has no scale-up decision between 10:32 and
  11:23, although the node count in it rises four times after the rollout: what added those nodes, and why,
  is not in the logs read here.
  - *Measured*, by the cluster's events and pod status: the deletions and their times; that the container of
    each replacement was started 3 to 4 seconds later, on another node; that 21 seconds after each deletion
    the replacement's start-up probe was still failing; that the third replacement was ready 25 seconds
    after the deletion. When the first two became ready was not recorded.
  - *Inferred, not measured*: that questions failed in those windows. `agent-api` has one pod, a deleted
    pod leaves its Service at once, and the page's API requests have nowhere else to go; but no probe was
    running, and nobody of the team asked the app anything from outside, between 10:40 and 11:04 UTC, so no
    failed request was recorded. Also inferred: that the conversations and the request counters were lost
    each time, because they live in the process that ended.
  - After runs 5 and 7 the autoscaler moved no `agent-api` pod. The outside probes of those runs ended less
    than a minute after their rolling updates, so they say nothing about the half hour after.
  - **What was changed:** since commit `9512e1c`, `agent-api` and `rag-api` each have a
    PodDisruptionBudget of at least one available pod
    ([`k8s/base/disruption-budgets.yaml`](../k8s/base/disruption-budgets.yaml)). An eviction of the only pod
    is then refused, and GKE's documentation lists such a budget among the reasons its autoscaler leaves a
    node in place. The refusal was seen on a local cluster
    ([`local_budgets.txt`](ms5_evidence/local_budgets.txt)).
  - **And what was seen on GKE afterwards** ([`gke_budgets.txt`](ms5_evidence/gke_budgets.txt)). Deploy run 9
    created the budgets at 11:55:53 UTC. From the end of its rolling update until the next rollout, 6 hours
    45 minutes later, Cloud Logging has not one event that ends or disturbs a pod of the app. The
    autoscaler's log gives its reason for keeping the node of `agent-api` and the node of `rag-api`:
    `no.scale.down.node.pod.not.enough.pdb`, with the pod's name. The next rollout (run 10, a teammate's
    merge) went through with the budgets in place, and in the 80 minutes after it the autoscaler again moved
    neither of the two; it did move one frontend pod, which has no budget. *Measured from outside*: 43 of 43
    rounds during the rolling update of run 9 and 1,154 of 1,154 in the 45 minutes 39 seconds after it.
    *Not measured*: the app from outside between 12:43 and 19:23 UTC (the laptop that asked was asleep),
    which includes the rolling update of run 10. *Not tried*: a node that fails, which no budget covers, and
    a node upgrade, for which GKE's documentation says a budget is waited for up to an hour.
- **Not looked at before the deployment: the region's quota for disks.** Every Autopilot node takes 100 GB of
  `SSD_TOTAL_GB` ("Persistent Disk SSD (GB)" in the console), of which `us-east1` allows this project 500.
  Read twice on 2026-12-12: 480 in use with four nodes (10:37 UTC, two minutes after the rolling update of
  run 8) and 280 with two nodes (11:04 UTC, the cluster at rest); 80 of each are the disks of the two stopped
  Milestone 2 VMs ([`cd_third_run.txt`](ms5_evidence/cd_third_run.txt)). The nodes' own disks count against
  the quota and are not in `gcloud compute disks list`. That rolling update took the cluster from two nodes
  to four, and at 10:57:27 the autoscaler's log shows five as the number it was heading for, for half a
  minute; four were the most that existed. So a rollout fits, and a fifth node would not: its pods would stay
  Pending. That has not happened. `scripts/deploy_gke.sh check` reports the CPU and address quotas and not
  this one. More is asked for in the console (IAM & Admin, Quotas & System Limits).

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

Not in the table: a real model. Its cost is bounded by the request limits (200 questions a day, 1 to 4
calls each); it has been on since 2026-12-13.

## 12. Clean-up

```bash
scripts/deploy_gke.sh destroy      # or scripts/destroy_gke.sh
```

**Not run against a real project yet (2026-12-15).** The cluster of 2026-12-12 still runs; its tear-down is
planned for the evening of December 16. What is known of `destroy` comes from its tests in
[`infra/tests/test_deploy_script.py`](../infra/tests/test_deploy_script.py), which run the script against
stand-ins of `gcloud`, `kubectl` and `pulumi`: without the word `destroy-fomo` it changes nothing; it deletes
the namespace before it runs `pulumi destroy`; it calls none of the commands that would delete the bucket, the
images or the Cloud Run services; it stops when Google gives no answer about the cluster; and it reports a load
balancer rule that outlived the cluster instead of deleting it. Whether Google then removes everything listed
below has not been seen.

What the script is written to do: it names the project, the Pulumi stack and everything that will go, and asks
for the word `destroy-fomo`. Then it deletes the namespace (so that GKE releases the load balancer) and runs
`pulumi destroy`, which deletes what the stack holds: the cluster, the four service accounts, their role
bindings and the GitHub pool (Google keeps the deleted pool for 30 days, at no cost; the next `deploy` creates
one with another id). It is not written to touch the data bucket, the images, the Cloud Run services, the tuned
model, the enabled APIs or the state bucket, and it prints the three things you may want to remove by hand
afterwards. After the first real run, check in the console that the cluster and the load balancer's forwarding
rule are gone.

The local cluster: `scripts/k8s_local.sh down`.

## 13. The old Cloud Run services

The three Cloud Run services of Milestones 3 and 4 are still there and still public (read again on 2026-12-12
10:18 UTC, without sending them anything: `fomo-agent-api`, `fomo-frontend` and `fomo-rag-api` all allow
`allUsers`; their revisions are those of November 21 and November 6;
[`cd_exposure.txt`](ms5_evidence/cd_exposure.txt)). `fomo-agent-api` runs with `FOMO_LLM=vertex` under an
identity that has `roles/aiplatform.user`, without the request limits that were merged on December 11, on at
most one instance that takes 20 requests at a time. Whoever has the URL can make it call Gemini, whether or
not we use it. `fomo-rag-api` keeps one instance running all the time and answers retrieval requests from
anyone. They must not be the showcase address, and they are not redeployed by anything in this milestone.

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
| The serving path stops calling the model after a 403 ([section 7](#7-which-model-answers), condition 2: done), but the stop lives in the pod's process: each restart of `agent-api` allows one more model call, which a 403 stops again. Calls already in flight when the 403 arrives finish | [`api.py`](../src/agent/agent/api.py), [`circuit.py`](../src/agent/agent/circuit.py); tests in `tests/test_serving_breaker.py` | Nick | one replica and a disruption budget keep restarts rare; `scripts/deploy_gke.sh llm fake` stops all calls for good |
| The request limits count questions per process and reset when the pod restarts; the daily cap therefore restarts with every rollout of `agent-api`, and with every other restart of its pod (the autoscaler caused three on 2026-12-12) | [`ratelimit.py`](../src/agent/agent/ratelimit.py) | Monica | one replica, the limits are always on, and a disruption budget that refuses an eviction of the pod |
| No sign-in. Anyone with the address can ask up to the limits | `src/agent/agent/api.py`, frontend | Nick, Ivy | only three API requests are reachable; a made-up `X-Forwarded-For` does not reset the per-client limit |
| The vector index was built from scraped READMEs, release notes and HN stories. It was reviewed as a whole on 2026-12-12 (`python -m rag audit`, [result](../src/rag/README.md#review-of-the-indexed-content)): 397 of its 139,307 chunks (0.29%, in 104 documents) match the content filter. Those passages are withheld from prompts, and since that review also from the `sources` of a response, which until then held the cited chunks as retrieved. Since 2026-12-13 the result table that `POST /ask` returns goes through the same filter: a withheld repository's name and description are withheld in its cells too, as in the answer prompt. What is left: the rules are lists of words and nobody has read every chunk; the index itself keeps the text. With the fake LLM, a "What is ...?" question returns one retrieved passage to the visitor (about 400 characters, with its title and address); other questions return a table from the database and the passages' ids ([`cd_exposure.txt`](ms5_evidence/cd_exposure.txt)) | `src/agent/agent/content_filter.py`, `src/rag/rag/audit.py` | Monica | none beyond the request limits: at most 200 questions a day in all |
| While `GKE_DEPLOY_ENABLED` is `true`, every push to `main` is rolled out to the public app, with no review step in between ([section 8](#limits-to-know)); it is `false` since 2026-12-14 01:52 UTC | `.github/workflows/deploy.yml`; the repository's settings | Zun; branch protection and reviewers: the repository's admin | the tests have to pass first; the workflow cannot change the model setting, IAM or the infrastructure; `GKE_DEPLOY_ENABLED=false` turns it off |
| `fomo-web`, a firewall rule left from Milestone 2, allows ports 3000 and 8000 from anywhere to every VM of the network, the cluster's nodes included | the project's firewall | team | nothing listens on those ports on the nodes (a connection is refused; the pods' ports are not the nodes'), and only port 80 of the load balancer answers from outside ([`cd_exposure.txt`](ms5_evidence/cd_exposure.txt)) |
| The OpenAI-compatible provider has no limit of its own beyond the request limits | `src/agent/agent/llm.py` | Nick | not selectable through the deploy script |
| The old Cloud Run services | [section 13](#13-the-old-cloud-run-services) | team | none |
| A kill switch, a persistent stop marker, API keys and a final payload check were written after Milestone 4 and never merged (they predate the December 4 changes to `main`) | not in this repository's history | Zun, Nick | the ConfigMap switch and the IAM setting above cover the "off" case only |

**If the page has to be closed for a while** (before the showcase, for example),
either of these is one command and one command back. Nothing below was run.

```bash
# first, so that a rollout does not undo it: set the repository variable GKE_DEPLOY_ENABLED to false

# a. take the page offline and keep its address: with no frontend pod the load balancer has nobody to send to
scripts/deploy_gke.sh scale 0          # back: scripts/deploy_gke.sh scale 2

# b. or let only known networks in: GKE narrows the load balancer's firewall rule to these ranges
kubectl patch service frontend -n fomo -p '{"spec":{"loadBalancerSourceRanges":["203.0.113.7/32"]}}'
#    back: kubectl patch service frontend -n fomo --type json -p '[{"op":"remove","path":"/spec/loadBalancerSourceRanges"}]'
```

Visitors of a showcase come from networks nobody knows in advance, so (b) is for the days before it, not for
the day itself.
