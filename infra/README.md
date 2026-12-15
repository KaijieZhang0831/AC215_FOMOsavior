# Infrastructure as code (Pulumi)

What the app needs from Google Cloud to run on Kubernetes, declared in Python. The Kubernetes objects
themselves are in [`k8s/`](../k8s/).

| Declared here ([`fomo_infra/stack.py`](fomo_infra/stack.py)) | Why |
|---|---|
| GKE Autopilot cluster `fomo` in `us-east1` | the Kubernetes cluster of Milestone 5; Google runs the nodes |
| service account `fomo-gke-nodes` | nodes pull images and write logs with a minimal identity, not the project's default compute account |
| service accounts `fomo-gke-agent`, `fomo-gke-rag` | Workload Identity: the pods read the data bucket without a key file |
| `roles/aiplatform.user` for `fomo-gke-agent` | **only while `vertexAccess` is `true`**; off by default, so a cluster on the fake LLM cannot reach a model; the team's stack has it `"true"` since 2026-12-13 (pull request 32) |
| pool `fomo-github-<8 digits>`, service account `fomo-gke-deployer` | a deploy workflow can sign in from this repository's `main` branch without a key. The digits change each time the stack is created: a deleted pool's id cannot be used again for 30 days |

Never declared, so `pulumi destroy` cannot delete them: the data bucket, the image repository and its images,
the Cloud Run services, the training pipeline's resources. The program only adds members to the bucket's and
the repository's access lists.

## State and settings

- **State**: any Pulumi backend works; the team's is a bucket of the project,
  `gs://ac215-508704-pulumi-state`, so no Pulumi Cloud account is needed. Pass it with `PULUMI_BACKEND_URL`
  and your own `pulumi login` is left alone.
- **Secrets**: none. The stack's passphrase is empty (`PULUMI_CONFIG_PASSPHRASE=""`), and the
  `encryptionsalt` line in [`Pulumi.gke.yaml`](Pulumi.gke.yaml) is its check value, not a secret.
- **Settings**: [`Pulumi.gke.yaml`](Pulumi.gke.yaml). A change there is a reviewed commit.

## Commands

Needs the [Pulumi CLI](https://www.pulumi.com/docs/install/), [uv](https://docs.astral.sh/uv/) and
`gcloud auth application-default login` as a project owner.

```bash
cd infra
export PULUMI_BACKEND_URL=gs://ac215-508704-pulumi-state PULUMI_CONFIG_PASSPHRASE=
pulumi stack select gke        # the first time: pulumi stack init gke
pulumi preview                 # what would change; changes nothing
pulumi up                      # creates the cluster (4 min 52 s on 2026-12-12) and the identities: costs money
pulumi destroy                 # deletes what the stack holds; not run against the project yet
```

## Tests

```bash
cd infra && uv run pytest -q tests
```

The tests build the program against Pulumi's mocks (no cloud, no credentials) and check the rules above:
one Autopilot cluster, no broad role, no key, no Vertex AI access unless asked for, nothing existing is
owned, and GitHub tokens are accepted from one repository and one branch only. The same folder holds the
tests of the Kubernetes manifests, of `scripts/deploy_gke.sh` (run against stand-ins of gcloud, kubectl and
pulumi) and of the two GitHub workflows.
