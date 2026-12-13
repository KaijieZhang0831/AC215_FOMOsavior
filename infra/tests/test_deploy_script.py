"""scripts/deploy_gke.sh, run for real against stand-ins of gcloud, kubectl, pulumi, curl and git (stubs.py).

What is checked is what the script would DO: which commands it runs, in which order, and above all which it
does not run. Nothing here reaches Google Cloud, a cluster or a model.
"""
from __future__ import annotations

import http.server
import os
import re
import shutil
import subprocess
import threading
import time

import pytest

from conftest import REAL_KUBECTL, ROOT
from stubs import ADDRESS, BASH, CONTEXT, PROJECT, Cloud

pytestmark = [pytest.mark.skipif(not BASH, reason="no bash (Git Bash on Windows)"),
              pytest.mark.skipif(not REAL_KUBECTL, reason="kubectl renders the manifests (kubectl kustomize)")]

# Anything that creates, changes or deletes: in the cloud, in the cluster, in the kubeconfig, or by asking a question.
CHANGES = re.compile(
    r"^gcloud .*( create| delete| update| deploy| add-iam-policy-binding| set-iam-policy| enable| submit| execute"
    r"| get-credentials| cp | rm )"
    r"|^kubectl .*( apply| create| delete| scale| set | patch| rollout restart| rollout undo| exec )"
    r"|^pulumi \[(?!file://).*\] .*( up| destroy| import| refresh|--create)"
    r"|^pulumi .*( up | destroy )"
    r"|^docker |^curl (POST|PUT|DELETE|PATCH) ")


def changes(run) -> list[str]:
    return [c for c in run.calls if CHANGES.search(c + " ")]


@pytest.fixture
def cloud(tmp_path):
    return Cloud(tmp_path)


# ---- nothing happens by accident ---------------------------------------------------------------------------

def test_without_arguments_it_explains_itself_and_does_nothing(cloud):
    run = cloud.run()
    assert run.code == 1 and "scripts/deploy_gke.sh check" in run.out and "scripts/deploy_gke.sh destroy" in run.out
    assert run.calls == []


def test_an_unknown_command_does_nothing(cloud):
    run = cloud.run("deploi")
    assert run.code == 1 and run.calls == []


@pytest.mark.parametrize("command", ["check", "plan", "deploy", "rollout", "verify", "status", "url", "llm",
                                     "scale", "scale-demo", "restart", "destroy"])
def test_another_gcloud_project_stops_every_command_before_its_first_request(cloud, command):
    run = cloud.cluster().run(command, "3", STUB_ACTIVE_PROJECT="some-other-project", FOMO_CONFIRM=PROJECT)
    assert run.code == 2, run.out
    assert "some-other-project" in run.out and PROJECT in run.out and "Nothing was done" in run.out
    assert run.calls == ["gcloud config get-value project"]


def test_a_gcp_project_variable_for_another_project_stops_before_gcloud_is_asked_anything(cloud):
    run = cloud.run("deploy", GCP_PROJECT="my-own-project", FOMO_CONFIRM=PROJECT)
    assert run.code == 2 and "my-own-project" in run.out and "Nothing was done" in run.out
    assert run.calls == []


def test_gcloud_set_to_no_project_is_refused_too(cloud):
    run = cloud.run("check", STUB_ACTIVE_PROJECT="")
    assert run.code == 2 and "'none'" in run.out


# ---- check -------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("command", ["check", "--check"])
def test_check_passes_on_a_project_that_is_ready_and_changes_nothing(cloud, command):
    run = cloud.run(command)
    assert run.code == 0, run.out
    assert "check: nothing stands in the way. Nothing was created or changed." in run.out
    assert "FAIL" not in run.out
    assert changes(run) == []
    # what it looked at: the data the pods will download, named in k8s/overlays/gke
    assert run.ran("storage cat", "gs://fomosavior-dvc-508704/serving/latest.json")
    assert run.ran("storage cat", "vector_db_20261121T201024Z.tar.gz.manifest.json")
    assert "data version fa1124059b1db141" in run.out and "139307 chunks" in run.out
    # and what it says about things a person has to know before a first deployment
    assert "there is no cluster fomo yet" in run.out
    assert "container.googleapis.com is not enabled yet" in run.out
    assert "gives agent-api's identity access to Vertex AI" in run.out   # on for the showcase (Pulumi.gke.yaml)
    assert "anyone can still call: fomo-agent-api fomo-frontend" in run.out
    assert "credits and budget are not visible" in run.out
    assert "CPU quota in us-east1: 200 free" in run.out


def test_check_reads_gcloud_answers_that_end_their_lines_the_windows_way(cloud):
    """gcloud on Windows writes CR LF. A CR left on a service's name made the next request ask about a
    service that does not exist, so only the last Cloud Run service was reported (seen on 2026-12-12)."""
    run = cloud.run("check", STUB_CRLF="1")
    assert run.code == 0, run.out
    assert "anyone can still call: fomo-agent-api fomo-frontend" in run.out
    assert "\r" not in "".join(run.ran("get-iam-policy"))
    assert "data version fa1124059b1db141" in run.out and "139307 chunks, 715906405 bytes" in run.out
    assert "CPU quota in us-east1: 200 free" in run.out and "FAIL" not in run.out


def test_a_small_cpu_quota_is_pointed_out_but_does_not_block(cloud):
    run = cloud.run("check", STUB_CPUS="4")
    assert run.code == 0 and "CPU quota in us-east1: 4 free; the cluster needs about 4 to 8" in run.out


def test_the_quota_of_external_addresses_is_reported_because_every_node_uses_one(cloud):
    """The project has 8 per region (read on 2026-12-12), and the cluster needs one per node plus one for the
    load balancer. Running out leaves pods Pending instead of failing the deployment, so it is said before."""
    run = cloud.run("check")                                     # 9 allowed, 1 in use
    assert run.code == 0, run.out
    assert "note  external addresses in us-east1: 8 free; one per node and one for the load balancer" in run.out
    assert "IN_USE_ADDRESSES" in run.out
    roomy = cloud.run("check", STUB_ADDRESSES="64")
    assert roomy.code == 0 and "ok    external addresses in us-east1: 63 free" in roomy.out


def test_every_gcloud_request_names_the_project_or_a_bucket_of_it(cloud):
    run = cloud.run("check")
    for call in run.ran("gcloud "):
        if "config get-value" in call or "auth list" in call:
            continue
        assert PROJECT in call or "gs://fomosavior-dvc-508704/" in call, call


@pytest.mark.parametrize("situation, words", [
    ({"STUB_BILLING": "False"}, "billing is not enabled"),
    ({"STUB_PROJECT_STATE": "DELETE_REQUESTED"}, "is not ACTIVE"),
    ({"STUB_ACCOUNT": ""}, "gcloud is not logged in"),
    ({"STUB_APIS": "compute.googleapis.com iam.googleapis.com serviceusage.googleapis.com storage.googleapis.com cloudbuild.googleapis.com"},
     "not enabled, and this script does not enable them: artifactregistry"),
    ({"STUB_NO_REPOSITORY": "1"}, "image repository fomo does not exist"),
    ({"STUB_NO_DATA": "1"}, "latest.json cannot be read"),
    ({"STUB_NO_INDEX": "1"}, "manifest.json cannot be read"),
    ({"STUB_INDEX_BYTES": "12"}, "its size is not the manifest's"),
])
def test_check_names_what_is_missing_and_fails(cloud, situation, words):
    run = cloud.run("check", **situation)
    assert run.code == 1, run.out
    assert words in run.out and "problem(s) above. Nothing was created or changed." in run.out
    assert changes(run) == []


def test_check_fails_without_the_tools_and_the_login_the_infrastructure_step_needs(cloud):
    run = cloud.run("check", without=("pulumi", "gke-gcloud-auth-plugin"), adc=False)
    assert run.code == 1
    assert "pulumi is not installed" in run.out and "gke-gcloud-auth-plugin is not installed" in run.out
    assert "no Application Default Credentials" in run.out


def test_a_policy_refusal_stops_the_script_at_that_request_and_nothing_is_retried(cloud):
    run = cloud.run("check", STUB_SUSPENDED_ON="projects describe")
    assert run.code == 3, run.out
    assert "CONSUMER_SUSPENDED" in run.out and "STOP: Google refused this request for a policy reason" in run.out
    assert "Nothing is retried" in run.out
    refused = run.ran("gcloud projects describe")
    assert len(refused) == 1                                   # asked once
    assert run.calls[-1] == refused[0]                         # and nothing after it


def test_a_policy_refusal_in_the_middle_of_a_deployment_stops_it_there(cloud):
    run = cloud.cluster().run("rollout", STUB_SUSPENDED_ON="builds submit")
    assert run.code == 3 and "STOP" in run.out
    assert len(run.ran("builds submit")) == 1                  # the first build was refused; no second one
    assert not run.ran("kubectl", "apply") and not run.ran("rollout")


def test_the_wording_of_the_model_restriction_counts_as_a_policy_refusal(cloud):
    """What Vertex AI answered for this project in November: a 403 that cites the terms of use."""
    refusal = ("ERROR: (gcloud) 403 PERMISSION_DENIED. Request rejected in accordance with our terms of use "
               "and policies. If you believe this is an error, please contact support.")
    run = cloud.run("check", STUB_SUSPENDED_ON="services list", STUB_REFUSAL=refusal)
    assert run.code == 3 and "STOP: Google refused this request for a policy reason" in run.out
    assert run.calls[-1].startswith("gcloud services list")


def test_an_ordinary_failure_is_not_taken_for_a_policy_refusal(cloud):
    """A permission that is simply missing, or a build log that says "violates", must not end the run with the
    policy message: that message tells people to stop and wait for Google."""
    denied = "ERROR: (gcloud) PERMISSION_DENIED: Permission 'compute.regions.list' denied on resource"
    run = cloud.run("check", STUB_SUSPENDED_ON="compute regions list", STUB_REFUSAL=denied)
    assert run.code == 0 and "STOP" not in run.out and "the quotas of us-east1 cannot be read" in run.out
    noisy = cloud.cluster().run("rollout", STUB_NOISE_ON="builds submit",
                                STUB_NOISE="npm warn: this release violates the peer dependency policy of react")
    assert noisy.code == 0 and "STOP" not in noisy.out and "deployment: all checks passed" in noisy.out


# ---- plan --------------------------------------------------------------------------------------------------

def test_plan_previews_a_first_deployment_without_creating_anything(cloud):
    run = cloud.run("plan")
    assert run.code == 0, run.out
    assert changes(run) == []
    previews = run.ran("pulumi [", " preview ")
    assert len(previews) == 1 and previews[0].startswith("pulumi [file://")   # a throw-away state on this machine
    assert not run.ran("pulumi [", " up ")
    assert "us-east1-docker.pkg.dev/ac215-508704/fomo/agent:abc1234 would be built" in run.out
    for thing in ("Deployment/agent-api", "Deployment/rag-api", "Deployment/frontend", "Service/frontend",
                  "NetworkPolicy/agent-api-from-frontend", "FOMO_LLM=fake"):
        assert thing in run.out
    assert "plan: nothing was created or changed." in run.out


def test_plan_on_an_existing_deployment_previews_against_its_real_state(cloud):
    run = cloud.cluster().run("--plan", STUB_IMAGES_EXIST="1")
    assert run.code == 0, run.out
    assert changes(run) == []
    assert run.ran("pulumi [gs://ac215-508704-pulumi-state]", " preview ", "--diff")
    assert "agent:abc1234 exists: not built again" in run.out


def test_plan_stops_at_a_failed_check(cloud):
    run = cloud.run("plan", STUB_BILLING="False")
    assert run.code == 1 and not run.by("pulumi")


def test_plan_previews_a_first_deployment_when_the_bucket_is_there_but_the_stack_is_not(cloud):
    (cloud.dir / "state-bucket").touch()
    run = cloud.run("plan")
    assert run.code == 0, run.out
    previews = run.ran("pulumi [", " preview ")
    assert len(previews) == 1 and previews[0].startswith("pulumi [file://") and changes(run) == []


def test_plan_does_not_take_a_state_it_cannot_read_for_a_first_deployment(cloud):
    """`plan` previews against a throw-away state only when Google says the bucket is not there, or Pulumi says
    the stack is not in it. Every other failure used to look the same, and gave the preview of a first
    deployment for a cluster that exists."""
    cloud.cluster()
    run = cloud.run("plan", STUB_STACK_ERROR="getting secrets manager: incorrect passphrase")
    assert run.code == 1, run.out
    assert "incorrect passphrase" in run.out and "cannot be opened" in run.out
    assert not run.ran("pulumi [", " preview ") and "no Pulumi state yet" not in run.out
    run = cloud.run("plan", STUB_NO_ANSWER="bucket")
    assert run.code == 1 and not run.by("pulumi")
    assert "cannot tell whether the Pulumi state bucket" in run.out


def test_check_fails_when_it_cannot_tell_whether_the_cluster_exists(cloud):
    apis = " ".join(f"{name}.googleapis.com" for name in
                    ("artifactregistry", "compute", "iam", "serviceusage", "storage", "cloudbuild", "container"))
    run = cloud.cluster().run("check", STUB_APIS=apis, STUB_NO_ANSWER="cluster")
    assert run.code == 1 and "FAIL  cannot tell whether the cluster fomo exists" in run.out
    assert cloud.run("check", STUB_APIS=apis).code == 0          # and with an answer it passes


# ---- deploy ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("confirmation", [{}, {"FOMO_CONFIRM": "yes"}, {"FOMO_CONFIRM": "fomo"}])
def test_deploy_changes_nothing_unless_the_project_id_is_given_as_confirmation(cloud, confirmation):
    run = cloud.run("deploy", **confirmation)
    assert run.code == 1, run.out
    assert "costs money" in run.out.replace("cost money", "costs money") and "Not confirmed: nothing was changed." in run.out
    assert changes(run) == []


def test_deploy_refuses_uncommitted_changes_because_the_tag_would_not_describe_the_images(cloud):
    run = cloud.run("deploy", STUB_GIT_DIRTY="k8s/base/agent-api.yaml", FOMO_CONFIRM=PROJECT)
    assert run.code == 1 and "uncommitted changes" in run.out and changes(run) == []
    assert cloud.run("deploy", STUB_GIT_DIRTY="x", ALLOW_DIRTY="1", FOMO_CONFIRM=PROJECT).code == 0


def test_a_first_deployment_runs_every_step_in_order_and_starts_on_the_fake_llm(cloud):
    run = cloud.run("deploy", FOMO_CONFIRM=PROJECT)
    assert run.code == 0, run.out
    order = [run.index("storage buckets create", "gs://ac215-508704-pulumi-state"),
             run.index("pulumi [gs://ac215-508704-pulumi-state]", "stack select gke --create"),
             run.index("pulumi [gs://ac215-508704-pulumi-state]", " up "),
             run.index("container clusters get-credentials fomo"),
             run.index("builds submit src/agent"),
             run.index("builds submit src/rag"),
             run.index("builds submit src/frontend"),
             run.index("kubectl", "apply -f k8s/base/namespace.yaml"),
             run.index("kubectl", "create configmap agent-llm --from-literal=FOMO_LLM=fake"),
             run.index("kubectl", "apply -f -"),
             run.index("rollout status deployment/frontend"),
             run.index("rollout status deployment/rag-api"),
             run.index("rollout status deployment/agent-api"),
             run.index("curl GET", f"http://{ADDRESS}/healthz")]
    assert order == sorted(order), run.calls
    # the state bucket is private and versioned
    assert run.ran("storage buckets create", "--uniform-bucket-level-access", "--public-access-prevention")
    assert run.ran("storage buckets update", "--versioning")
    # images: tagged with the commit; the page is built to call /api on its own address
    assert run.ran("builds submit src/agent", "--tag us-east1-docker.pkg.dev/ac215-508704/fomo/agent:abc1234")
    assert run.ran("builds submit src/frontend", "_IMAGE=us-east1-docker.pkg.dev/ac215-508704/fomo/frontend-k8s:abc1234,_VITE_API_URL=/api")
    # manifests: the commit in place of the placeholder, and no word about a real model anywhere
    assert "fomo/agent:abc1234" in run.applied and "fomo/rag:abc1234" in run.applied and "GIT_SHA" not in run.applied
    # the page that was built is the page the pods run, and it is not the Cloud Run page (fomo/frontend:<commit>)
    assert "fomo/frontend-k8s:abc1234" in run.applied and "fomo/frontend:" not in run.applied + " ".join(run.calls)
    assert "FOMO_LLM" not in run.applied and cloud.llm == "fake"
    assert not [c for c in run.calls if "vertex" in c.lower()]
    # verification: the chunk count of the manifest against the running service, the hop from agent-api to
    # rag-api, and one fake-LLM question whose retrieval went through rag-api
    assert "rag-api serves the whole index (139307 of 139307 chunks)" in run.out
    assert "PASS  agent-api reaches rag-api through its Service" in run.out
    assert "PASS  its retrieval went through rag-api: chunks in the trace, no retrieval error" in run.out
    assert run.ran("curl POST", f"http://{ADDRESS}/api/ask")
    assert f"app: http://{ADDRESS}" in run.out and "deployment: all checks passed" in run.out
    assert "FAIL" not in run.out


def test_every_kubectl_call_names_the_cluster_of_this_project(cloud):
    run = cloud.run("deploy", FOMO_CONFIRM=PROJECT)
    kubectl = run.ran("kubectl ")
    assert kubectl and all(f"--context {CONTEXT}" in c for c in kubectl), kubectl


def test_a_redeployment_never_touches_the_model_setting_and_asks_a_real_model_nothing(cloud):
    cloud.cluster(llm="vertex")
    run = cloud.run("deploy", FOMO_CONFIRM=PROJECT, STUB_IMAGES_EXIST="1")
    assert run.code == 0, run.out
    assert cloud.llm == "vertex"                                 # left exactly as the model owner set it
    assert not run.ran("configmap agent-llm", "create")
    assert "FOMO_LLM" not in run.applied
    assert not run.ran("storage buckets create") and not run.ran("builds submit")   # nothing is made twice
    assert not [c for c in run.calls if c.startswith("curl POST")]                  # no question to a real model
    assert "FOMO_LLM=vertex: a real model answers, so this script asked nothing" in run.out
    # the hop to rag-api is still checked: it reads a status page from inside the cluster and asks no model
    assert "PASS  agent-api reaches rag-api through its Service" in run.out


def test_the_state_is_in_the_projects_bucket_whatever_the_callers_shell_exports(cloud):
    """With a PULUMI_BACKEND_URL of one's own exported, `deploy` recorded the cluster in that backend while it
    said the state was in the project's bucket: the team, and a later `destroy`, would not have found it."""
    run = cloud.run("deploy", FOMO_CONFIRM=PROJECT, PULUMI_BACKEND_URL="s3://someone-elses-state",
                    PULUMI_CONFIG_PASSPHRASE="not-this-stacks", PULUMI_CONFIG_PASSPHRASE_FILE="/nonexistent/passphrase")
    assert run.code == 0, run.out
    pulumi = run.by("pulumi")
    assert len(pulumi) >= 2 and all(c.startswith("pulumi [gs://ac215-508704-pulumi-state] ") for c in pulumi), pulumi
    assert not [c for c in pulumi if "(with a passphrase)" in c]      # the stack's passphrase is the empty one


def test_deploy_stops_before_any_change_when_the_check_fails(cloud):
    run = cloud.run("deploy", FOMO_CONFIRM=PROJECT, STUB_NO_INDEX="1")
    assert run.code == 1 and "Nothing was created or changed." in run.out and changes(run) == []


def test_verification_fails_when_the_running_index_is_not_the_published_one(cloud):
    run = cloud.cluster().run("verify", STUB_CHUNKS="8")
    assert run.code == 1 and "FAIL  rag-api serves the whole index (8 of 139307 chunks)" in run.out


def test_verification_waits_until_a_new_agent_pod_is_reached_through_its_service(cloud):
    """`rollout` and a second `deploy` verify at once after the rollout. In the moment between "the pod is
    ready" and "its Service sends to it", nginx answers /api/health with 502, and a deployment that was fine
    would have been reported as failed."""
    run = cloud.cluster().run("verify", STUB_AGENT_LATE="2")
    assert run.code == 0, run.out
    assert "FAIL" not in run.out and "deployment: all checks passed" in run.out
    assert len(run.ran("curl GET", "/api/health")) == 4          # 502 twice, answered, then the check's own request


def test_verification_fails_when_agent_api_does_not_reach_rag_api(cloud):
    """Every pod ready, the page served, a question answered: and retrieval cut all the same, because an answer
    falls back to keyword search. The hop is checked by itself, and the question's own trace is read."""
    run = cloud.cluster().run("verify", STUB_RAG_CUT="1", FOMO_ROUTE_WAIT="2")
    assert run.code == 1, run.out
    assert "FAIL  agent-api reaches rag-api through its Service" in run.out
    assert "FAIL  its retrieval went through rag-api: chunks in the trace, no retrieval error" in run.out
    assert "PASS  one question goes through the whole app" in run.out      # the answer alone would not have told
    assert "deployment: 2 check(s) FAILED" in run.out


def test_verification_waits_until_rag_api_is_reached_through_its_service(cloud):
    """The moment after rag-api's rollout, as for agent-api above: ready, and not yet sent to."""
    run = cloud.cluster().run("verify", STUB_RAG_LATE="2")
    assert run.code == 0, run.out
    assert "FAIL" not in run.out and "PASS  agent-api reaches rag-api through its Service" in run.out
    # refused twice, reached, then the check's own request
    assert len(run.ran("kubectl", "exec deploy/agent-api", "rag-api:8001")) == 4


def test_verification_fails_when_the_agent_runs_another_model_than_the_cluster_is_set_to(cloud):
    cloud.cluster(llm="fake")
    (cloud.dir / "llm").write_text("fake", encoding="utf-8")
    run = cloud.run("verify", STUB_RETRIEVER="corpus")
    assert run.code == 1 and "FAIL  agent-api retrieves with keyword search plus rag-api (hybrid)" in run.out


# ---- rollout (what the deploy workflow runs) -------------------------------------------------------------

def test_rollout_builds_applies_and_verifies_without_touching_the_infrastructure(cloud):
    run = cloud.cluster().run("rollout")
    assert run.code == 0, run.out
    assert not run.by("pulumi") and not run.ran("storage buckets create")
    assert len(run.ran("builds submit")) == 3 and run.ran("kubectl", "apply -f -")
    # it asks for none of the things only a project owner may read
    assert not run.ran("billing") and not run.ran("services list") and not run.ran("projects describe")
    assert cloud.llm == "fake" and "deployment: all checks passed" in run.out


def test_rollout_needs_a_cluster(cloud):
    run = cloud.run("rollout")
    assert run.code == 1 and "there is no cluster fomo" in run.out and changes(run) == []


@pytest.mark.parametrize("command", ["rollout", "destroy"])
def test_no_answer_about_the_cluster_is_not_taken_for_no_cluster(cloud, command):
    """A login that ran out or a lost connection is not "there is no cluster". `destroy` went straight to
    `pulumi destroy` then: the cluster deleted without its namespace, the load balancer left behind."""
    run = cloud.cluster().run(command, STUB_NO_ANSWER="cluster", FOMO_CONFIRM="destroy-fomo")
    assert run.code == 1, run.out
    assert "cannot tell whether the cluster fomo exists" in run.out
    assert "refreshing your current auth tokens" in run.out          # Google's own words are shown
    assert changes(run) == [] and not run.ran("pulumi [", " destroy ")


def test_a_rollout_that_does_not_finish_is_undone_and_fails(cloud):
    run = cloud.cluster().run("rollout", STUB_ROLLOUT_FAILS="agent-api")
    assert run.code == 1 and "the rollout did not finish for: agent-api" in run.out
    assert run.ran("kubectl", "rollout undo deployment/agent-api")
    assert not run.ran("rollout undo deployment/frontend") and not run.ran("rollout undo deployment/rag-api")
    assert not [c for c in run.calls if c.startswith("curl")]    # a failed rollout is not verified as if it had worked


def test_images_can_be_built_with_docker_as_the_workflow_does(cloud):
    run = cloud.cluster().run("rollout", BUILD="docker")
    assert run.code == 0, run.out
    assert not run.ran("builds submit")
    assert run.ran("docker build", "fomo/frontend-k8s:abc1234", "--build-arg VITE_API_URL=/api", "src/frontend")
    assert len(run.ran("docker push")) == 3 and run.ran("docker push", "fomo/frontend-k8s:abc1234")


def test_images_that_exist_for_this_commit_are_not_built_again(cloud):
    run = cloud.cluster().run("rollout", STUB_IMAGES_EXIST="1")
    assert run.code == 0 and not run.ran("builds submit") and not run.by("docker")
    assert "is already in the repository: not built again" in run.out


def test_rollout_refuses_uncommitted_changes_as_deploy_does(cloud):
    """An existing tag is never built again. So an image built once from a checkout with local changes, under
    the commit's name, would be what every later rollout of that commit runs, the deploy workflow's too."""
    run = cloud.cluster().run("rollout", STUB_GIT_DIRTY="src/agent/agent/api.py")
    assert run.code == 1 and "uncommitted changes" in run.out and changes(run) == []
    assert cloud.run("rollout", STUB_GIT_DIRTY="x", ALLOW_DIRTY="1").code == 0


def test_the_tag_of_an_earlier_commit_rolls_out_its_images_and_builds_nothing(cloud):
    """Going back by hand: TAG=<the last good commit>. Its images exist, so they are applied as they are."""
    run = cloud.cluster().run("rollout", TAG="0ld1234", STUB_IMAGES_EXIST="1")
    assert run.code == 0, run.out
    assert not run.ran("builds submit") and not run.by("docker")
    assert "fomo/agent:0ld1234" in run.applied and "fomo/frontend-k8s:0ld1234" in run.applied
    assert "abc1234" not in run.applied                         # (the commit the stand-in git has checked out)


def test_no_image_is_built_under_the_name_of_a_commit_that_is_not_checked_out(cloud):
    """The same command when that commit's images are not there. Built from this checkout, they would carry
    the earlier commit's name and this checkout's code, and "going back" would roll out what one is on."""
    run = cloud.cluster().run("rollout", TAG="0ld1234")
    assert run.code == 1, run.out
    assert "there is no image agent:0ld1234, and this checkout is at abc1234, not at 0ld1234" in run.out
    assert not run.ran("builds submit") and not run.by("docker") and not run.ran("kubectl", "apply")
    assert not [c for c in run.calls if c.startswith("curl")]


# ---- which model answers -----------------------------------------------------------------------------------

def test_llm_shows_the_setting_and_changes_nothing(cloud):
    run = cloud.cluster(llm="fake").run("llm")
    assert run.code == 0 and "FOMO_LLM=fake" in run.out and "may not call Vertex AI" in run.out
    assert [c for c in changes(run) if "get-credentials" not in c] == []


def test_the_real_model_is_refused_while_the_agents_identity_has_no_access(cloud):
    run = cloud.cluster(llm="fake").run("llm", "vertex", FOMO_CONFIRM="real-model")
    assert run.code == 1 and "has no access to Vertex AI" in run.out and "Nothing was changed" in run.out
    assert cloud.llm == "fake" and not run.ran("kubectl", "apply") and not run.ran("rollout restart")


@pytest.mark.parametrize("confirmation", [{}, {"FOMO_CONFIRM": PROJECT}, {"FOMO_CONFIRM": "vertex"}])
def test_the_real_model_is_refused_without_its_own_confirmation(cloud, confirmation):
    run = cloud.cluster(llm="fake").run("llm", "vertex", STUB_VERTEX_IAM="1", **confirmation)
    assert run.code == 1 and "Not confirmed: nothing was changed." in run.out
    assert "10 questions a minute per client, 30 a minute and 200 a day in total" in run.out   # the limits it shows
    assert cloud.llm == "fake" and not run.ran("rollout restart")


def test_switching_the_real_model_on_restarts_the_agent_and_asks_it_no_question(cloud):
    run = cloud.cluster(llm="fake").run("llm", "vertex", STUB_VERTEX_IAM="1", FOMO_CONFIRM="real-model")
    assert run.code == 0, run.out
    assert cloud.llm == "vertex" and run.ran("kubectl", "rollout restart deployment/agent-api")
    assert [c for c in run.calls if c.startswith("curl")] == [f"curl GET http://{ADDRESS}/api/health"]
    assert "This script asked no question" in run.out


def test_the_real_model_switch_names_what_must_be_true_first(cloud):
    """The conditions are printed before the confirmation, condition 2 with how the serving path's stop
    after a 403 behaves (api.py) and where it shows."""
    run = cloud.cluster(llm="fake").run("llm", "vertex", STUB_VERTEX_IAM="1")
    assert run.code == 1 and cloud.llm == "fake"
    for words in ("Google's answer on the project is known", "after a policy refusal (403)",
                  "model_stopped", "You are the team's model owner"):
        assert words in run.out, words


def test_switching_back_to_the_fake_llm_needs_no_confirmation(cloud):
    run = cloud.cluster(llm="vertex").run("llm", "fake")
    assert run.code == 0, run.out
    assert cloud.llm == "fake" and "no model is called" in run.out


def test_the_fake_switch_stops_the_pod_that_calls_the_model_before_a_new_one_starts(cloud):
    """A rolling restart (maxUnavailable: 0) leaves the pod with the real model answering until its replacement
    is ready: minutes while the data downloads, and for good if the replacement never starts."""
    run = cloud.cluster(llm="vertex").run("llm", "fake")
    assert run.code == 0, run.out
    order = [run.index("kubectl", "apply -f -"),                        # the setting says fake
             run.index("scale deployment/agent-api --replicas 0"),     # no new pod can start with the old one
             run.index("delete pods -l app=agent-api", "--grace-period 1"),
             run.index("get pods -l app=agent-api"),                   # none is left, and that is looked at
             run.index("scale deployment/agent-api --replicas 1"),
             run.index("rollout status deployment/agent-api")]
    assert order == sorted(order), run.calls
    assert not run.ran("rollout restart")
    assert "nothing on this cluster can call a model now" in run.out


@pytest.mark.parametrize("situation", [{"STUB_DELETE_FAILS": "1"}, {"STUB_POD_STAYS": "1"}])
def test_the_fake_switch_does_not_report_success_while_the_old_pod_is_there(cloud, situation):
    run = cloud.cluster(llm="vertex").run("llm", "fake", **situation)
    assert run.code == 1, run.out
    assert "The Deployment is at 0 replicas" in run.out and "no model is called" not in run.out
    assert not run.ran("scale deployment/agent-api --replicas 1")     # nothing is started on top of it
    assert cloud.llm == "fake"                                        # the setting itself is fake already


def test_llm_accepts_nothing_but_fake_and_vertex(cloud):
    run = cloud.cluster(llm="fake").run("llm", "openai")
    assert run.code == 1 and "usage" in run.out and cloud.llm == "fake"


# ---- scaling -----------------------------------------------------------------------------------------------

def test_scale_changes_the_frontend_and_only_the_frontend(cloud):
    run = cloud.cluster().run("scale", "3")
    assert run.code == 0, run.out
    assert run.ran("kubectl", "scale deployment/frontend --replicas 3")
    assert not run.ran("scale deployment/agent-api") and not run.ran("scale deployment/rag-api")
    assert cloud.cluster().run("scale", "many").code == 1


def test_the_scaling_demonstration_loads_the_health_path_only(cloud):
    run = cloud.cluster().run("scale-demo")
    assert run.code == 0, run.out
    up, down = run.index("scale deployment/frontend --replicas 4"), run.index("scale deployment/frontend --replicas 2")
    assert up < down
    requests = {c for c in run.calls if c.startswith("curl")}
    assert requests == {f"curl GET http://{ADDRESS}/healthz"}    # never /api/ask: no model call, even on a real model
    assert "status 200:" in run.out and "scaling demonstration: all checks passed" in run.out


@pytest.mark.parametrize("path", ["/api/ask", "/", "/api/sessions/x"])
def test_the_load_helper_refuses_every_path_but_the_two_status_paths(cloud, path):
    """scripts/k8s_checks.sh is shared by the local and the GKE script. Its background load must never be
    pointed at a path that could cost a model call, whoever calls it later."""
    log = cloud.dir / "calls.log"
    log.write_text("", encoding="utf-8")
    done = subprocess.run([BASH, "-c", f'. scripts/k8s_checks.sh; BASE=http://{ADDRESS}; load_start {path}; sleep 1; load_stop'],
                          cwd=ROOT, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL,
                          env={**os.environ, "PATH": f"{cloud.bin}{os.pathsep}{os.environ['PATH']}",
                               "STUB_LOG": log.as_posix(), "STUB_DIR": cloud.dir.as_posix()})
    assert done.returncode == 1 and f"refusing to load {path}" in done.stdout
    assert log.read_text(encoding="utf-8") == ""                 # not one request was sent


def test_a_load_whose_script_ended_early_stops_by_itself(cloud):
    """`scale-demo` and the failure drills request the app in a background loop. When a step in between fails,
    the script ends (set -e) and nothing calls load_stop: the loop used to go on requesting the app until
    someone found the process. It now ends with the script that started it."""
    log = cloud.dir / "calls.log"
    log.write_text("", encoding="utf-8")
    env = {**os.environ, "PATH": f"{cloud.bin}{os.pathsep}{os.environ['PATH']}",
           "STUB_LOG": log.as_posix(), "STUB_DIR": cloud.dir.as_posix()}
    script = (f'. scripts/k8s_checks.sh; BASE=http://{ADDRESS}; load_start /healthz; '
              'printf %s "$LOAD_STOP" > "$STUB_DIR/stop-path"; sleep 2; exit 7')
    try:
        # (no pipe of this test is handed to the script: a loop that lived on would keep it open, and the
        # test would wait for it instead of failing)
        done = subprocess.run([BASH, "-c", script], cwd=ROOT, env=env, timeout=60, stdin=subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        assert done.returncode == 7
        time.sleep(2)                                            # the request that was under way may finish
        sent = log.read_text(encoding="utf-8").count("curl GET")
        assert sent > 0                                          # it was requesting while the script ran
        time.sleep(3)
        assert log.read_text(encoding="utf-8").count("curl GET") == sent     # and not one request after it
    finally:
        # if the loop did not end by itself, end it here: a failing test must not leave it running either
        subprocess.run([BASH, "-c", 'touch "$(cat "$STUB_DIR/stop-path")"'], cwd=ROOT, env=env, timeout=60,
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# ---- waiting for the app after a rollout -----------------------------------------------------------------
# `kubectl rollout status` returns when the pods are ready, and the cluster sends a Service's traffic to a new
# pod only a moment later. The first run of the CI job on GitHub asked its first question in that moment: the
# agent's connection to rag-api was refused and the check of the retrieved chunks failed. The scripts now
# wait for the answer itself (wait_for in scripts/k8s_checks.sh).

def with_checks(cloud, script: str, **env: str):
    """A snippet with scripts/k8s_checks.sh loaded, the stand-in curl first on the PATH and BASE set."""
    log = cloud.dir / "calls.log"
    log.write_text("", encoding="utf-8")
    done = subprocess.run([BASH, "-c", f". scripts/k8s_checks.sh; BASE=http://{ADDRESS}; {script}"], cwd=ROOT,
                          capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL,
                          env={**os.environ, "PATH": f"{cloud.bin}{os.pathsep}{os.environ['PATH']}",
                               "STUB_LOG": log.as_posix(), "STUB_DIR": cloud.dir.as_posix(), **env})
    return done, [c for c in log.read_text(encoding="utf-8").splitlines() if c.strip()]


def test_waiting_goes_on_at_the_first_success_and_says_nothing_meanwhile(cloud):
    third = 'third() { echo noise; echo try >> "$STUB_DIR/tries"; [ "$(grep -c try "$STUB_DIR/tries")" -ge 3 ]; }'
    done, _ = with_checks(cloud, f'{third}; wait_for 30 third; echo "result $?"')
    assert done.stdout.strip() == "result 0", done.stdout + done.stderr    # the attempts' own output is not shown
    assert (cloud.dir / "tries").read_text(encoding="utf-8").count("try") == 3


def test_waiting_gives_up_at_its_limit_and_leaves_the_decision_to_the_caller(cloud):
    started = time.monotonic()
    done, _ = with_checks(cloud, 'set -e; wait_for 3 false || echo "gave up"; echo "went on"')
    assert done.stdout.split() == ["gave", "up", "went", "on"], done.stdout + done.stderr
    # not at once and not much later than asked. The shell counts whole seconds, so "3" is between 2 and 3.
    assert 2 <= time.monotonic() - started < 30


def test_an_entry_that_answers_with_an_error_does_not_count_as_answering(cloud):
    """Between "the pod is ready" and "its Service sends to it", nginx answers /api/health with 502. That is
    an answer, but not the app's: the wait goes on until the status is a success."""
    done, calls = with_checks(cloud, 'wait_for 30 entry_answers /api/health; echo "result $?"', STUB_AGENT_LATE="2")
    assert done.stdout.strip() == "result 0", done.stdout + done.stderr
    assert calls == [f"curl GET http://{ADDRESS}/api/health"] * 3          # refused twice, then answered


@pytest.mark.skipif(not shutil.which("curl"), reason="the curl of this machine")
def test_the_curl_of_this_machine_tells_an_answer_from_an_error_as_the_local_script_runs_it():
    """Every other test here uses a stand-in for curl. This one runs entry_answers with the real one against a
    server on this machine, with MSYS_NO_PATHCONV=1 as scripts/k8s_local.sh sets it. In Git Bash that setting
    hands a Windows curl the path /dev/null as it is: with `-o /dev/null` every request counted as failed,
    and `up` waited 90 s for an app that was answering. The stand-in could not show that; Linux did not."""
    class Entry(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200 if self.path == "/api/health" else 502)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Entry)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        script = (f'. scripts/k8s_checks.sh; BASE=http://127.0.0.1:{server.server_address[1]}; '
                  'entry_answers /api/health; echo "answering $?"; entry_answers /gone; echo "error $?"')
        done = subprocess.run([BASH, "-c", script], cwd=ROOT, capture_output=True, text=True, timeout=60,
                              stdin=subprocess.DEVNULL,
                              env={**os.environ, "MSYS_NO_PATHCONV": "1", "NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1"})
    finally:
        server.shutdown()
        server.server_close()
    assert done.stdout.split() == ["answering", "0", "error", "22"], done.stdout + done.stderr


# ---- render and destroy ----------------------------------------------------------------------------------

def test_render_needs_no_cloud_and_no_cluster(cloud):
    run = cloud.run("render", TAG="v1")
    assert run.code == 0 and run.calls == []
    assert "us-east1-docker.pkg.dev/ac215-508704/fomo/agent:v1" in run.out and "GIT_SHA" not in run.out


@pytest.mark.parametrize("confirmation", [{}, {"FOMO_CONFIRM": PROJECT}, {"FOMO_CONFIRM": "destroy"}])
def test_destroy_deletes_nothing_without_its_own_confirmation(cloud, confirmation):
    run = cloud.cluster().run("destroy", **confirmation)
    assert run.code == 1 and "Not confirmed: nothing was changed." in run.out
    assert PROJECT in run.out and "Pulumi stack gke" in run.out          # it says what it is about to delete
    assert changes(run) == []


def test_destroy_removes_the_app_then_the_infrastructure_and_nothing_that_existed_before(cloud):
    run = cloud.cluster().run("destroy", FOMO_CONFIRM="destroy-fomo")
    assert run.code == 0, run.out
    assert run.index("kubectl", "delete namespace fomo") < run.index("pulumi [", " destroy ")   # the load balancer first
    for never in ("storage rm", "storage buckets delete", "artifacts docker images delete", "artifacts repositories delete",
                  "run services delete", "run services update", "projects delete", "services disable", "ai "):
        assert not run.ran("gcloud", never), never
    assert "Not touched: the bucket and its data, the images, the Cloud Run services" in run.out


def test_destroy_without_a_cluster_still_removes_the_rest_of_the_infrastructure(cloud):
    cloud.cluster()
    (cloud.dir / "cluster").unlink()                 # for example after a `pulumi up` that failed half-way
    run = cloud.run("destroy", FOMO_CONFIRM="destroy-fomo")
    assert run.code == 0, run.out
    assert "there is no cluster fomo: nothing to delete inside it" in run.out
    assert not run.by("kubectl") and run.ran("pulumi [gs://ac215-508704-pulumi-state]", " destroy ")
    # the answer Google gives while the Kubernetes Engine API is off means the same: no cluster
    assert cloud.run("destroy", FOMO_CONFIRM="destroy-fomo", STUB_NO_ANSWER="api-off").code == 0


def test_destroy_where_nothing_was_deployed_says_so_and_asks_nothing(cloud):
    run = cloud.run("destroy")
    assert run.code == 0, run.out
    assert "there is nothing to delete" in run.out and changes(run) == [] and not run.by("pulumi")


def test_destroy_reports_a_load_balancer_rule_that_outlived_the_cluster(cloud):
    run = cloud.cluster().run("destroy", FOMO_CONFIRM="destroy-fomo", STUB_LEFT_RULES="a1b2c3d4 us-east1")
    assert run.code == 1, run.out
    assert run.ran("compute forwarding-rules list", "fomo/frontend")
    assert "WARNING" in run.out and "a1b2c3d4 us-east1" in run.out and "still costs money" in run.out
    assert not run.ran("forwarding-rules delete")                # shown, not deleted


def test_destroy_gke_sh_is_the_same_command(cloud):
    text = (ROOT / "scripts/destroy_gke.sh").read_text(encoding="utf-8")
    assert 'exec "$(dirname "$0")/deploy_gke.sh" destroy "$@"' in text
    done = subprocess.run([BASH, "-n", (ROOT / "scripts/destroy_gke.sh").as_posix()], capture_output=True)
    assert done.returncode == 0
