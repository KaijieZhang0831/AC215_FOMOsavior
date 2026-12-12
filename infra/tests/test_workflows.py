"""The GitHub Actions workflows (.github/workflows), read as data. What a push to main can and cannot set in
motion is decided in these files, so the rules are checked here and not only stated in the documentation:

  - nothing that runs on a push or a pull request can reach a model, a cloud project or a secret;
  - the deploy workflow does nothing until the team switches it on, cannot run from a branch or a fork,
    cannot touch infrastructure or the model setting, and never takes the cluster back to an older commit.
"""
from __future__ import annotations

import re

import pytest
import yaml

from conftest import ROOT

WORKFLOWS = sorted((ROOT / ".github/workflows").glob("*.y*ml"))


def load(name: str) -> dict:
    return yaml.safe_load((ROOT / ".github/workflows" / name).read_text(encoding="utf-8"))


def triggers(workflow: dict) -> dict:
    on = workflow.get("on", workflow.get(True))      # YAML 1.1 reads the key `on` as the boolean true
    if isinstance(on, str):
        return {on: None}
    if isinstance(on, list):
        return dict.fromkeys(on)
    return on


# the workflows nobody has to start: a push, a pull request or a schedule does
AUTOMATIC = [path for path in WORKFLOWS
             if {"push", "pull_request", "pull_request_target", "schedule"}
             & set(triggers(yaml.safe_load(path.read_text(encoding="utf-8"))))]


def steps(workflow: dict) -> list[dict]:
    return [step for job in workflow["jobs"].values() for step in job.get("steps", [])]


def commands(workflow: dict) -> str:
    return "\n".join(step.get("run", "") for step in steps(workflow))


# What no automatic run may start: the pipeline, a fine-tuning job, an evaluation or benchmark against a model,
# a Cloud Run deployment, or anything that creates infrastructure or changes which model answers.
FORBIDDEN = re.compile(
    r"run_pipeline|deploy_cloudrun|gcloud run (deploy|jobs)|gcloud ai |pulumi (up|destroy|import|refresh)"
    r"|deploy_gke\.sh (--)?(deploy|destroy|llm|restart|scale)|destroy_gke"
    r"|-m (agent|training) (evaluate|compare|baseline|tune|pipeline|optimi[sz]e)"
    r"|(agent|training) evaluate")


# ---- every workflow ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_no_workflow_starts_training_an_evaluation_a_cloud_run_deployment_or_infrastructure(path):
    workflow = yaml.safe_load(path.read_text(encoding="utf-8"))
    found = FORBIDDEN.findall(commands(workflow))
    assert not found, f"{path.name} runs {found}"


@pytest.mark.parametrize("path", AUTOMATIC, ids=lambda p: p.name)
def test_what_runs_on_a_push_or_a_pull_request_gets_no_secret_and_no_cloud_identity(path):
    """A push to main starts these by itself, and a pull request can come from anyone with access. With no
    secret and no identity token, such a run cannot reach the project or a model, whatever its steps say."""
    text = path.read_text(encoding="utf-8")
    workflow = yaml.safe_load(text)
    assert "secrets." not in text, f"{path.name} reads a secret"
    scopes = [workflow.get("permissions", {}), *(job.get("permissions", {}) for job in workflow["jobs"].values())]
    for permissions in scopes:
        assert permissions != "write-all"
        assert not isinstance(permissions, dict) or permissions.get("id-token") != "write", path.name
    assert "pull_request_target" not in triggers(workflow)
    assert not re.search(r"google-github-actions/auth|aws-actions/configure-aws-credentials|azure/login", text)
    for step in steps(workflow):
        assert not re.search(r"(^|[ ;&|(])(gcloud|gsutil|bq) ", step.get("run", "")), step.get("name")


def test_the_tests_workflow_runs_everything_on_the_fake_llm_without_google_credentials():
    assert "test.yml" in [path.name for path in AUTOMATIC]     # it is what a push to main starts
    workflow = load("test.yml")
    assert set(triggers(workflow)) == {"push", "pull_request"}
    assert workflow["permissions"] == {"contents": "read"}
    env = workflow["env"]
    assert env["FOMO_LLM"] == "fake"
    assert env["GOOGLE_APPLICATION_CREDENTIALS"].startswith("/nonexistent/")     # a path that cannot exist
    for name, job in workflow["jobs"].items():                 # and no job or step puts a real setting back
        for scope in (job, *job.get("steps", [])):
            assert "FOMO_LLM" not in scope.get("env", {}), name
            assert "GOOGLE_APPLICATION_CREDENTIALS" not in scope.get("env", {}), name
    assert not re.search(r"FOMO_LLM=(?!fake)", commands(workflow))
    # the gate the milestone asks for, and the two jobs that test the deployment itself
    assert "--cov-fail-under=70" in commands(workflow)
    assert {"infra", "kubernetes"} <= set(workflow["jobs"])
    for script in re.findall(r"scripts/(\w+\.sh)", commands(workflow)):
        assert script in ("k8s_local.sh", "e2e_local.sh"), script      # the local, credential-free scripts only


# ---- the deploy workflow -----------------------------------------------------------------------------------

def rollout() -> dict:
    (job,) = load("deploy.yml")["jobs"].values()
    return job


def test_the_deploy_workflow_is_off_until_the_team_switches_it_on():
    """Every condition is on the one job, so while the variable is unset the run is skipped before a runner
    starts: no checkout, no sign-in, nothing."""
    condition = " ".join(rollout()["if"].split())
    assert condition.startswith("vars.GKE_DEPLOY_ENABLED == 'true' && ")
    assert "||" not in condition.split("(", 1)[0]              # nothing can stand in for the switch
    assert "github.ref == 'refs/heads/main'" in condition


def test_the_deploy_workflow_follows_a_passed_tests_run_on_main_of_this_repository_only():
    workflow = load("deploy.yml")
    assert set(triggers(workflow)) == {"workflow_run", "workflow_dispatch"}      # never a push or a pull request
    assert triggers(workflow)["workflow_run"] == {"workflows": ["tests"], "types": ["completed"], "branches": ["main"]}
    assert load("test.yml")["name"] == "tests"
    condition = " ".join(rollout()["if"].split())
    for part in ("github.event.workflow_run.conclusion == 'success'",
                 "github.event.workflow_run.event == 'push'",                     # not a pull request's run
                 "github.event.workflow_run.head_repository.full_name == github.repository"):   # not a fork's
        assert part in condition, part


def test_the_deploy_workflow_holds_no_key_and_can_only_roll_out():
    text = (ROOT / ".github/workflows/deploy.yml").read_text(encoding="utf-8")
    workflow = load("deploy.yml")
    assert workflow["permissions"] == {"contents": "read", "id-token": "write"}
    assert "secrets." not in text and "credentials_json" not in text           # Workload Identity Federation, no key
    scripts = re.findall(r"deploy_gke\.sh (\S+)", commands(workflow))
    assert sorted(set(scripts)) == ["rollout", "status"]
    assert rollout()["env"]["FOMO_LLM"] == "fake"
    assert workflow["concurrency"] == {"group": "deploy-gke", "cancel-in-progress": False}   # one rollout at a time
    # the project is the one of the stack file, read from the checkout, never typed into the workflow
    assert "ac215" not in text


def test_the_deploy_workflow_never_takes_the_cluster_back_to_an_older_commit():
    """A tests run that finishes late, or is run again days later, is still "success on main" for its commit.
    Everything that touches the cloud waits for the step that compares that commit with the head of main."""
    job = rollout()
    names = [step.get("id") or step.get("name") or step.get("uses") for step in job["steps"]]
    guard = names.index("newest")
    assert job["steps"][0]["uses"].startswith("actions/checkout@") and guard == 1
    script = job["steps"][guard]["run"]
    assert "git fetch" in script and "origin main" in script and '[ "$head" = "$COMMIT" ]' in script
    assert job["env"]["COMMIT"] == "${{ github.event.workflow_run.head_sha || github.sha }}"
    for step in job["steps"][guard + 1:]:
        assert "steps.newest.outputs.rollout == 'true'" in step.get("if", ""), step.get("name") or step.get("uses")
