"""What the app needs from Google Cloud to run on Kubernetes, and nothing else.

  cluster      GKE Autopilot, regional, on the project's default network. Google runs the nodes; the pods are
               billed for what they request (k8s/base). Workload Identity is always on in Autopilot.
  nodes        a service account of their own with the minimal node role and read access to the image
               repository, instead of the project's default compute service account (which is an editor).
  workloads    one Google service account per Python service. The Kubernetes service accounts fomo/agent-api
               and fomo/rag-api, and only they, may act as them (Workload Identity): no key is created.
                 fomo-gke-agent   reads the data bucket; may call Vertex AI only while vertexAccess is true
                 fomo-gke-rag     reads the data bucket
  deployment   optional: an identity GitHub Actions can take on from one repository and one branch
               (Workload Identity Federation, no key) to push images and roll them out. Its pool is
               fomo-github-<8 digits>: new digits each time the stack is created (see below, at the pool).

Not managed here, on purpose: the data bucket, the image repository and its images, the Cloud Run services
of Milestones 3 and 4, the training pipeline's resources. The program only ADDS members to the bucket's and
the repository's access lists (non-authoritative IAM members), so `pulumi destroy` takes those members away
again and deletes nothing that existed before. The Kubernetes objects themselves are k8s/ (Kustomize),
applied by scripts/deploy_gke.sh and by the deploy workflow.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import pulumi
import pulumi_gcp as gcp

from .settings import AGENT_KSA, RAG_KSA, Settings

GITHUB_ISSUER = "https://token.actions.githubusercontent.com"


@dataclass
class Deployment:
    resources: dict[str, pulumi.Resource] = field(default_factory=dict)
    outputs: dict[str, pulumi.Input] = field(default_factory=dict)

    def add(self, key: str, resource: pulumi.Resource) -> pulumi.Resource:
        self.resources[key] = resource
        return resource


def _member(email: pulumi.Output[str]) -> pulumi.Output[str]:
    return email.apply(lambda e: f"serviceAccount:{e}")


def build(s: Settings) -> Deployment:
    d = Deployment()

    # ---- APIs. Left enabled on destroy: other things in the project use them too. --------------------------
    # cloudresourcemanager: project-level role bindings go through it, and the project did not have it on.
    apis = ["container.googleapis.com", "cloudresourcemanager.googleapis.com"]
    if s.github_repository:
        apis += ["iamcredentials.googleapis.com", "sts.googleapis.com"]
    enabled = [
        d.add(f"api-{api.split('.')[0]}", gcp.projects.Service(
            f"api-{api.split('.')[0]}", project=s.project, service=api, disable_on_destroy=False))
        for api in apis
    ]
    after_apis = pulumi.ResourceOptions(depends_on=enabled)

    # ---- nodes -------------------------------------------------------------------------------------------
    nodes = d.add("nodes", gcp.serviceaccount.Account(
        "nodes", project=s.project, account_id="fomo-gke-nodes",
        display_name="FOMOsavior GKE nodes",
        description="Runs the nodes of the cluster: logs, metrics and image pulls only"))
    node_role = d.add("nodes-role", gcp.projects.IAMMember(
        "nodes-role", project=s.project, role="roles/container.defaultNodeServiceAccount",
        member=_member(nodes.email), opts=after_apis))
    node_images = d.add("nodes-images", gcp.artifactregistry.RepositoryIamMember(
        "nodes-images", project=s.project, location=s.region, repository=s.image_repository,
        role="roles/artifactregistry.reader", member=_member(nodes.email)))

    # ---- cluster -----------------------------------------------------------------------------------------
    cluster = d.add("cluster", gcp.container.Cluster(
        "cluster",
        project=s.project,
        name=s.cluster,
        location=s.region,
        description="FOMOsavior (Harvard AC215, Milestone 5)",
        enable_autopilot=True,
        release_channel=gcp.container.ClusterReleaseChannelArgs(channel="REGULAR"),
        ip_allocation_policy=gcp.container.ClusterIpAllocationPolicyArgs(),   # VPC-native, ranges chosen by GKE
        cluster_autoscaling=gcp.container.ClusterClusterAutoscalingArgs(
            auto_provisioning_defaults=gcp.container.ClusterClusterAutoscalingAutoProvisioningDefaultsArgs(
                service_account=nodes.email)),
        resource_labels={"app": "fomosavior", "managed-by": "pulumi"},
        # A course project that is torn down after grading: `pulumi destroy` must be able to delete it.
        deletion_protection=False,
        opts=pulumi.ResourceOptions(
            depends_on=[*enabled, node_role, node_images],
            custom_timeouts=pulumi.CustomTimeouts(create="40m", update="40m", delete="30m"))))

    # ---- workloads -----------------------------------------------------------------------------------------
    def workload(key: str, account_id: str, title: str, ksa: str) -> gcp.serviceaccount.Account:
        account = d.add(key, gcp.serviceaccount.Account(
            key, project=s.project, account_id=account_id, display_name=title,
            description=f"Identity of the Kubernetes service account {s.namespace}/{ksa} (Workload Identity)"))
        d.add(f"{key}-bucket", gcp.storage.BucketIAMMember(
            f"{key}-bucket", bucket=s.data_bucket, role="roles/storage.objectViewer",
            member=_member(account.email)))
        # the cluster creates the project's workload identity pool, which this member names
        d.add(f"{key}-workload-identity", gcp.serviceaccount.IAMMember(
            f"{key}-workload-identity", service_account_id=account.name,
            role="roles/iam.workloadIdentityUser", member=s.workload_member(ksa),
            opts=pulumi.ResourceOptions(depends_on=[cluster])))
        return account

    agent = workload("agent", "fomo-gke-agent", "FOMOsavior agent-api on GKE", AGENT_KSA)
    rag = workload("rag", "fomo-gke-rag", "FOMOsavior rag-api on GKE", RAG_KSA)
    if s.vertex_access:
        d.add("agent-vertex", gcp.projects.IAMMember(
            "agent-vertex", project=s.project, role="roles/aiplatform.user", member=_member(agent.email),
            opts=after_apis))

    d.outputs.update({
        "project": s.project,
        "region": s.region,
        "cluster": cluster.name,
        "namespace": s.namespace,
        "agentServiceAccount": agent.email,
        "ragServiceAccount": rag.email,
        "nodeServiceAccount": nodes.email,
        "vertexAccess": s.vertex_access,
        "getCredentials": cluster.name.apply(
            lambda name: f"gcloud container clusters get-credentials {name} --region {s.region} --project {s.project}"),
    })

    # ---- deployment from GitHub Actions ------------------------------------------------------------------
    if s.github_repository:
        deployer = d.add("deployer", gcp.serviceaccount.Account(
            "deployer", project=s.project, account_id="fomo-gke-deployer",
            display_name="FOMOsavior deploy workflow",
            description=f"GitHub Actions of {s.github_repository} ({s.deploy_branch}): push images, roll them out"))
        # A deleted pool keeps its id for 30 days, and Google refuses a new pool with that id meanwhile
        # (iam/docs/manage-workload-identity-pools-providers). With a fixed id, a `deploy` after a `destroy`
        # would fail here for a month. So the id ends in digits of the deploy account's unique id, which
        # Google assigns when the account is created: a new id whenever the stack is created anew, the same id
        # for as long as it lives. Deleted pools disappear by themselves after the 30 days.
        pool = d.add("github-pool", gcp.iam.WorkloadIdentityPool(
            "github-pool", project=s.project,
            workload_identity_pool_id=deployer.unique_id.apply(lambda unique: f"fomo-github-{unique[-8:]}"),
            display_name="GitHub Actions",
            description="Workflows of the FOMOsavior repository",
            opts=after_apis))
        provider = d.add("github-provider", gcp.iam.WorkloadIdentityPoolProvider(
            "github-provider", project=s.project,
            workload_identity_pool_id=pool.workload_identity_pool_id,
            workload_identity_pool_provider_id="github",
            display_name="GitHub OIDC",
            oidc=gcp.iam.WorkloadIdentityPoolProviderOidcArgs(issuer_uri=GITHUB_ISSUER),
            attribute_mapping={
                "google.subject": "assertion.sub",
                "attribute.repository": "assertion.repository",
                "attribute.ref": "assertion.ref",
            },
            # Tokens of any other repository, and of any other branch of this one (a pull request's
            # included), are refused here, before a role is even looked at.
            attribute_condition=(f'assertion.repository == "{s.github_repository}" && '
                                 f'assertion.ref == "refs/heads/{s.deploy_branch}"')))
        d.add("deployer-github", gcp.serviceaccount.IAMMember(
            "deployer-github", service_account_id=deployer.name, role="roles/iam.workloadIdentityUser",
            member=pool.name.apply(
                lambda name: f"principalSet://iam.googleapis.com/{name}/attribute.repository/{s.github_repository}")))
        d.add("deployer-images", gcp.artifactregistry.RepositoryIamMember(
            "deployer-images", project=s.project, location=s.region, repository=s.image_repository,
            role="roles/artifactregistry.writer", member=_member(deployer.email)))
        # Kubernetes objects in the project's clusters (Deployments, Services, ConfigMaps ...), not the
        # clusters themselves and no IAM: the workflow can roll out, it cannot create or delete infrastructure.
        d.add("deployer-kubernetes", gcp.projects.IAMMember(
            "deployer-kubernetes", project=s.project, role="roles/container.developer",
            member=_member(deployer.email), opts=after_apis))
        # Read the data bucket: before and after a rollout the workflow checks that the data version and the
        # vector index the pods download are there (scripts/deploy_gke.sh rollout).
        d.add("deployer-bucket", gcp.storage.BucketIAMMember(
            "deployer-bucket", bucket=s.data_bucket, role="roles/storage.objectViewer",
            member=_member(deployer.email)))
        d.outputs.update({
            "deployServiceAccount": deployer.email,
            "workloadIdentityProvider": provider.name,
        })
    return d
