"""What the Pulumi program declares, checked without a cloud: the cluster, who may do what, and what the
program must never own. Each test names the rule it protects."""
from __future__ import annotations

import re

import pytest

from conftest import NUMBER, PROJECT, Recorder, of_type, one, settings
from fomo_infra.settings import Settings

ROLES_NEVER_GRANTED = {"roles/owner", "roles/editor", "roles/storage.admin", "roles/storage.objectAdmin",
                       "roles/iam.serviceAccountTokenCreator", "roles/iam.serviceAccountUser",
                       "roles/container.admin", "roles/aiplatform.admin"}


def roles_of(resources, email: str) -> set[str]:
    return {r.inputs["role"] for r in resources
            if r.inputs.get("member") == f"serviceAccount:{email}" and "role" in r.inputs}


def email(account_id: str) -> str:
    return f"{account_id}@{PROJECT}.iam.gserviceaccount.com"


# ---- the cluster -----------------------------------------------------------------------------------------

def test_one_autopilot_cluster_in_the_configured_region(deploy):
    resources, outputs = deploy(settings())
    clusters = of_type(resources, "container/cluster:Cluster")
    assert len(clusters) == 1
    c = clusters[0].inputs
    assert c["enableAutopilot"] is True
    assert (c["name"], c["location"], c["project"]) == ("fomo", "us-east1", PROJECT)
    assert c["releaseChannel"] == {"channel": "REGULAR"}
    assert outputs["cluster"] == "fomo"
    assert outputs["getCredentials"] == f"gcloud container clusters get-credentials fomo --region us-east1 --project {PROJECT}"


def test_the_cluster_can_be_destroyed_after_grading(deploy):
    resources, _ = deploy(settings())
    assert one(resources, "cluster").inputs["deletionProtection"] is False


def test_nodes_run_as_their_own_service_account_not_the_default_compute_one(deploy):
    resources, outputs = deploy(settings())
    autoscaling = one(resources, "cluster").inputs["clusterAutoscaling"]
    assert autoscaling["autoProvisioningDefaults"]["serviceAccount"] == email("fomo-gke-nodes")
    assert roles_of(resources, email("fomo-gke-nodes")) == {"roles/container.defaultNodeServiceAccount",
                                                             "roles/artifactregistry.reader"}
    assert outputs["nodeServiceAccount"] == email("fomo-gke-nodes")


def test_the_apis_the_program_needs_are_enabled_and_never_disabled_on_destroy(deploy):
    resources, _ = deploy(settings())
    services = of_type(resources, "projects/service:Service")
    assert {s.inputs["service"] for s in services} == {"container.googleapis.com",
                                                       "cloudresourcemanager.googleapis.com"}
    assert all(s.inputs["disableOnDestroy"] is False for s in services)


# ---- workload identities ---------------------------------------------------------------------------------

def test_each_python_service_has_an_identity_that_can_only_read_the_bucket(deploy):
    resources, outputs = deploy(settings())
    assert roles_of(resources, email("fomo-gke-agent")) == {"roles/storage.objectViewer"}
    assert roles_of(resources, email("fomo-gke-rag")) == {"roles/storage.objectViewer"}
    for name in ("agent-bucket", "rag-bucket"):
        assert one(resources, name).inputs["bucket"] == "demo-bucket"
    assert outputs["agentServiceAccount"] == email("fomo-gke-agent")
    assert outputs["ragServiceAccount"] == email("fomo-gke-rag")


def test_only_the_two_kubernetes_service_accounts_may_act_as_them(deploy):
    resources, _ = deploy(settings())
    agent, rag = one(resources, "agent-workload-identity").inputs, one(resources, "rag-workload-identity").inputs
    assert agent["role"] == rag["role"] == "roles/iam.workloadIdentityUser"
    assert agent["member"] == f"serviceAccount:{PROJECT}.svc.id.goog[fomo/agent-api]"
    assert rag["member"] == f"serviceAccount:{PROJECT}.svc.id.goog[fomo/rag-api]"
    assert agent["serviceAccountId"].endswith(email("fomo-gke-agent"))
    assert rag["serviceAccountId"].endswith(email("fomo-gke-rag"))


def test_without_vertex_access_no_identity_can_reach_a_model(deploy):
    """The default. With the fake LLM the agent's identity has no Vertex AI permission at all."""
    resources, outputs = deploy(settings(vertex_access=False))
    granted = {r.inputs.get("role") for r in resources}
    assert not {role for role in granted if role and "aiplatform" in role}
    assert outputs["vertexAccess"] is False


def test_vertex_access_grants_the_user_role_to_the_agent_only(deploy):
    resources, outputs = deploy(settings(vertex_access=True))
    vertex = [r for r in resources if r.inputs.get("role") == "roles/aiplatform.user"]
    assert [r.inputs["member"] for r in vertex] == [f"serviceAccount:{email('fomo-gke-agent')}"]
    assert "roles/aiplatform.user" not in roles_of(resources, email("fomo-gke-rag"))
    assert outputs["vertexAccess"] is True


def test_no_key_is_ever_created(deploy):
    for s in (settings(), settings(vertex_access=True, github_repository="owner/repo")):
        resources, _ = deploy(s)
        assert not of_type(resources, "serviceaccount/key:Key")


# ---- what the program must not own -----------------------------------------------------------------------

@pytest.mark.parametrize("s", [settings(), settings(vertex_access=True, github_repository="owner/repo")])
def test_existing_data_images_and_services_are_never_managed(deploy, s):
    """`pulumi destroy` deletes what the program declared. The bucket, the image repository, the Cloud Run
    services and the project itself must therefore never be declared: only members are added to them."""
    resources, _ = deploy(s)
    types = {r.type for r in resources}
    forbidden = {"gcp:storage/bucket:Bucket", "gcp:storage/bucketObject:BucketObject",
                 "gcp:artifactregistry/repository:Repository", "gcp:cloudrunv2/service:Service",
                 "gcp:cloudrun/service:Service", "gcp:organizations/project:Project",
                 "gcp:vertex/aiEndpoint:AiEndpoint"}
    assert not types & forbidden
    # access lists are extended member by member, never replaced as a whole
    assert not {t for t in types if t.endswith("IAMBinding") or t.endswith("IAMPolicy")
                or t.endswith("IamBinding") or t.endswith("IamPolicy")}


@pytest.mark.parametrize("s", [settings(), settings(vertex_access=True, github_repository="owner/repo")])
def test_no_broad_role_is_granted_to_anything(deploy, s):
    resources, _ = deploy(s)
    granted = {r.inputs["role"] for r in resources if "role" in r.inputs}
    assert not granted & ROLES_NEVER_GRANTED
    assert not [r for r in resources if r.inputs.get("member") in ("allUsers", "allAuthenticatedUsers")]


# ---- deployment from GitHub Actions ----------------------------------------------------------------------

def test_without_a_repository_there_is_no_deployment_identity(deploy):
    resources, outputs = deploy(settings(github_repository=""))
    assert not of_type(resources, "WorkloadIdentityPool") and not of_type(resources, "WorkloadIdentityPoolProvider")
    assert not [r for r in resources if r.inputs.get("accountId") == "fomo-gke-deployer"]
    assert "workloadIdentityProvider" not in outputs and "deployServiceAccount" not in outputs


def test_github_tokens_are_accepted_from_one_repository_and_one_branch_only(deploy):
    resources, outputs = deploy(settings(github_repository="owner/repo", deploy_branch="main"))
    provider = one(resources, "github-provider").inputs
    assert provider["oidc"] == {"issuerUri": "https://token.actions.githubusercontent.com"}
    assert provider["attributeCondition"] == ('assertion.repository == "owner/repo" && '
                                              'assertion.ref == "refs/heads/main"')
    assert provider["attributeMapping"]["attribute.repository"] == "assertion.repository"
    binding = one(resources, "deployer-github").inputs
    assert binding["role"] == "roles/iam.workloadIdentityUser"
    assert binding["member"] == (f"principalSet://iam.googleapis.com/projects/{NUMBER}/locations/global/"
                                 "workloadIdentityPools/fomo-github-87654321/attribute.repository/owner/repo")
    assert outputs["workloadIdentityProvider"].endswith("/workloadIdentityPools/fomo-github-87654321/providers/github")
    assert outputs["deployServiceAccount"] == email("fomo-gke-deployer")


def test_a_stack_that_is_created_again_gets_a_pool_with_another_id(deploy):
    """Google keeps a deleted pool's id for 30 days and refuses a new pool with it meanwhile. With a fixed id,
    `deploy` after a `destroy` failed at the pool for a month. The id follows the deploy account's unique id,
    which Google assigns anew each time the account is created."""
    ids = []
    for unique_id in ("100000000000087654321", "117000000000011112222"):
        resources, outputs = deploy(settings(github_repository="owner/repo"), unique_id)
        pool = one(resources, "github-pool").inputs["workloadIdentityPoolId"]
        assert re.fullmatch(r"fomo-github-\d{8}", pool) and 4 <= len(pool) <= 32      # what Google accepts as an id
        assert one(resources, "github-provider").inputs["workloadIdentityPoolId"] == pool
        assert f"/workloadIdentityPools/{pool}/providers/github" in outputs["workloadIdentityProvider"]
        ids.append(pool)
    assert ids == ["fomo-github-87654321", "fomo-github-11112222"]


def test_the_deploy_identity_can_push_images_roll_out_and_read_the_data_it_checks_and_nothing_else(deploy):
    resources, _ = deploy(settings(github_repository="owner/repo"))
    assert roles_of(resources, email("fomo-gke-deployer")) == {"roles/artifactregistry.writer",
                                                                "roles/container.developer",
                                                                "roles/storage.objectViewer"}
    assert one(resources, "deployer-bucket").inputs["bucket"] == "demo-bucket"
    services = {s.inputs["service"] for s in of_type(resources, "projects/service:Service")}
    assert services == {"container.googleapis.com", "cloudresourcemanager.googleapis.com",
                        "iamcredentials.googleapis.com", "sts.googleapis.com"}


# ---- settings --------------------------------------------------------------------------------------------

@pytest.mark.parametrize("changes, message", [
    ({"project": "Not A Project"}, "project"),
    ({"region": ""}, "region"),
    ({"data_bucket": "gs://demo-bucket"}, "dataBucket"),
    ({"data_bucket": "demo-bucket/serving"}, "dataBucket"),
    ({"data_bucket": ""}, "dataBucket"),
    ({"namespace": "Fomo"}, "namespace"),
    ({"github_repository": "just-a-name"}, "githubRepository"),
    ({"github_repository": 'o/r" || true || "'}, "githubRepository"),
    ({"deploy_branch": 'main" || true || "'}, "deployBranch"),
])
def test_settings_that_cannot_be_right_are_refused_before_anything_is_declared(changes, message):
    with pytest.raises(ValueError, match=message):
        settings(**changes)


def test_the_committed_stack_file_is_read_as_pulumi_reads_it():
    """Pulumi.gke.yaml as committed, through Settings.from_config: for the team's project and its existing
    bucket and repository. Vertex AI access is on for the showcase (a reviewed change of 2026-12-13); turning
    it off again is a reviewed change to that file and to the assertion below."""
    from pathlib import Path

    import pulumi
    import yaml

    root = Path(__file__).resolve().parents[1]
    project = yaml.safe_load((root / "Pulumi.yaml").read_text(encoding="utf-8"))["name"]
    config = yaml.safe_load((root / "Pulumi.gke.yaml").read_text(encoding="utf-8"))["config"]
    # the project's name decides which keys `pulumi.Config()` reads: a renamed project would read none
    pulumi.runtime.set_mocks(Recorder(), project=project, stack="gke", preview=True)
    pulumi.runtime.set_all_config({key: str(value) for key, value in config.items()})
    try:
        s = Settings.from_config()
    finally:
        pulumi.runtime.set_all_config({})
    assert s.vertex_access is True, "the committed stack grants Vertex AI access for the showcase"
    assert (s.project, s.region, s.cluster, s.namespace) == ("ac215-508704", "us-east1", "fomo", "fomo")
    assert (s.data_bucket, s.image_repository) == ("fomosavior-dvc-508704", "fomo")
    assert (s.github_repository, s.deploy_branch) == ("KaijieZhang0831/AC215_FOMOsavior", "main")
    assert s.workload_member("agent-api") == "serviceAccount:ac215-508704.svc.id.goog[fomo/agent-api]"
