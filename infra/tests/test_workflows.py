"""The GitHub Actions workflows (.github/workflows), read as data. What a push to main can and cannot set in
motion is decided in these files, so the rules are checked here and not only stated in the documentation:

  - nothing that runs on a push or a pull request can reach a model, a cloud project or a secret;
  - the deploy workflow does nothing until the team switches it on, cannot run from a branch or a fork,
    cannot touch infrastructure or the model setting, and never takes the cluster back to an older commit.

The two steps that decide whether a commit may be rolled out are also run, as a runner runs them (bash -e),
against a throw-away git repository and a stand-in for GitHub's CLI.
"""
from __future__ import annotations

import os
import re
import subprocess

import pytest
import yaml

from conftest import ROOT
from stubs import BASH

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
    # the identity token for Google, and read access to this repository's runs for the question "did the
    # tests pass?"; nothing the job's own token could change in the repository
    assert workflow["permissions"] == {"contents": "read", "id-token": "write", "actions": "read"}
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
    assert job["steps"][0]["uses"].startswith("actions/checkout@")
    for step in job["steps"][:guard]:                 # nothing before the guard signs in or reaches the cluster
        assert not re.search(r"google-github-actions|deploy_gke|gcloud|kubectl|docker",
                             step.get("uses", "") + step.get("run", "")), step.get("name")
    script = job["steps"][guard]["run"]
    assert "git fetch" in script and "origin main" in script and '[ "$head" = "$COMMIT" ]' in script
    assert job["env"]["COMMIT"] == "${{ github.event.workflow_run.head_sha || github.sha }}"
    for step in job["steps"][guard + 1:]:
        assert "steps.newest.outputs.rollout == 'true'" in step.get("if", ""), step.get("name") or step.get("uses")


def test_the_sign_in_file_does_not_make_the_runners_checkout_look_changed():
    """google-github-actions/auth writes gha-creds-<random>.json into the checkout. The rollout script refuses
    a checkout with uncommitted changes, so git has to ignore that file. (The first automatic rollout, run 5
    of the workflow, reported "uncommitted changes" on a fresh clone because of it.)"""
    probe = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--is-inside-work-tree"], capture_output=True, text=True)
    if probe.returncode != 0:
        pytest.skip("not a git checkout")
    ignored = subprocess.run(["git", "-C", str(ROOT), "check-ignore", "-q", "gha-creds-67e74e23878eb5af.json"])
    assert ignored.returncode == 0
    for path in ("src/agent/agent/api.py", "k8s/base/agent-api.yaml", "creds.json"):   # and nothing broader than that
        assert subprocess.run(["git", "-C", str(ROOT), "check-ignore", "-q", path]).returncode == 1, path
    (sign_in,) = [s for s in rollout()["steps"] if "google-github-actions/auth" in s.get("uses", "")]
    assert "create_credentials_file" not in sign_in.get("with", {})       # gcloud and docker need the file


# ---- the two gates, run ------------------------------------------------------------------------------------

needs_bash = pytest.mark.skipif(not BASH, reason="no bash (Git Bash on Windows)")

GH = r'''#!/usr/bin/env bash
echo "gh $*" >> "$STUB_LOG"
[ -z "${STUB_GH_FAILS:-}" ] || { echo "gh: Resource not accessible by integration (HTTP 403)" >&2; exit 1; }
printf '%s\n' "${STUB_GH_ANSWER-1}"
'''


def step_named(fragment: str) -> dict:
    (step,) = [s for s in rollout()["steps"] if fragment in (s.get("id") or s.get("name") or "")]
    return step


def run_step(step: dict, tmp, cwd=None, **env: str):
    """One `run:` step as a GitHub runner starts it (bash -e): exit status, what it printed, what it wrote to
    GITHUB_OUTPUT, and what it wrote to the run's summary."""
    script, output, summary = tmp / "step.sh", tmp / "output.txt", tmp / "summary.md"
    script.write_text(step["run"], encoding="utf-8", newline="\n")
    output.write_text("", encoding="utf-8")
    summary.write_text("", encoding="utf-8")
    keep = {k: v for k, v in os.environ.items() if not k.startswith(("GITHUB_", "GH_", "STUB_"))}
    keep.update(GITHUB_OUTPUT=output.as_posix(), GITHUB_STEP_SUMMARY=summary.as_posix(), **env)
    done = subprocess.run([BASH, "-e", script.as_posix()], cwd=cwd or tmp, env=keep, capture_output=True,
                          text=True, timeout=120, stdin=subprocess.DEVNULL, encoding="utf-8", errors="replace")
    return done.returncode, done.stdout + done.stderr, output.read_text(encoding="utf-8"), summary.read_text(encoding="utf-8")


def test_a_rollout_started_by_hand_asks_for_a_passed_tests_run_of_that_very_commit():
    """`Run workflow` has no tests run in front of it, and the head of main may be a commit whose tests failed
    or have not finished. The question goes to GitHub before anything signs in to Google."""
    job = rollout()
    asked = step_named("Did the tests pass")
    assert asked["if"] == "github.event_name == 'workflow_dispatch'"
    assert asked["env"] == {"GH_TOKEN": "${{ github.token }}"}              # the job's own token, read-only here
    query = re.search(r'gh api "([^"]+)"', asked["run"]).group(1)
    assert query.startswith("repos/$GITHUB_REPOSITORY/actions/workflows/test.yml/runs?")
    for part in ("head_sha=$COMMIT", "branch=main", "event=push", "status=success"):   # as the automatic way in
        assert part in query.split("?", 1)[1].split("&"), part
    sign_in = [i for i, step in enumerate(job["steps"]) if "google-github-actions/auth" in step.get("uses", "")]
    assert job["steps"].index(asked) < sign_in[0]
    # the automatic way in is not asked twice: there the tests run itself is the event
    assert "github.event.workflow_run.conclusion == 'success'" in " ".join(job["if"].split())


@needs_bash
@pytest.mark.parametrize("gh, code, said", [
    ({"STUB_GH_ANSWER": "1"}, 0, "The tests passed for `0123456`."),
    ({"STUB_GH_ANSWER": "3"}, 0, "The tests passed for `0123456`."),          # run more than once
    ({"STUB_GH_ANSWER": "0"}, 1, "nothing was rolled out"),                   # failed, running, or never run
    ({"STUB_GH_ANSWER": ""}, 1, "nothing was rolled out"),                    # an answer that is no number
    ({"STUB_GH_ANSWER": "null"}, 1, "nothing was rolled out"),
    ({"STUB_GH_FAILS": "1"}, 1, ""),                                          # GitHub could not be asked
])
def test_started_by_hand_only_a_commit_whose_tests_passed_goes_on(tmp_path, gh, code, said):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "gh").write_text(GH, encoding="utf-8", newline="\n")
    (bin_dir / "gh").chmod(0o755)
    log = tmp_path / "calls.log"
    log.write_text("", encoding="utf-8")
    commit = "0123456789abcdef0123456789abcdef01234567"
    status, out, _, summary = run_step(
        step_named("Did the tests pass"), tmp_path, PATH=str(bin_dir) + os.pathsep + os.environ.get("PATH", ""),
        STUB_LOG=log.as_posix(), COMMIT=commit, GITHUB_REPOSITORY="someone/some-repo", GH_TOKEN="not-a-token", **gh)
    assert (status == 0) == (code == 0), out
    assert said in summary and (code == 0 or "The tests passed" not in summary)
    (call,) = log.read_text(encoding="utf-8").splitlines()                  # one question, about this commit
    assert f"repos/someone/some-repo/actions/workflows/test.yml/runs?head_sha={commit}&" in call
    assert "not-a-token" not in out + summary + call


@needs_bash
def test_the_guard_lets_the_newest_commit_of_main_through_and_no_older_one(tmp_path):
    """The step itself, against a repository whose main moves on while a run for the older commit waits."""
    def git(where, *args: str) -> str:
        done = subprocess.run(["git", "-C", str(where), "-c", "user.name=test", "-c", "user.email=test@example.invalid",
                               "-c", "commit.gpgsign=false", *args], capture_output=True, text=True, timeout=120)
        assert done.returncode == 0, done.stderr
        return done.stdout.strip()

    origin, checkout = tmp_path / "origin", tmp_path / "checkout"
    origin.mkdir()
    git(origin, "init", "--quiet", "--initial-branch", "main")
    git(origin, "commit", "--quiet", "--allow-empty", "-m", "first")
    first = git(origin, "rev-parse", "HEAD")
    git(tmp_path, "clone", "--quiet", origin.as_uri(), str(checkout))      # (file://: a fetch by depth needs it)
    guard = step_named("newest")
    steps = tmp_path / "steps"
    steps.mkdir()

    status, out, output, summary = run_step(guard, steps, cwd=checkout, COMMIT=first)
    assert status == 0 and "rollout=true" in output and summary == "", out

    git(origin, "commit", "--quiet", "--allow-empty", "-m", "second")
    second = git(origin, "rev-parse", "HEAD")
    status, out, output, summary = run_step(guard, steps, cwd=checkout, COMMIT=first)   # the run for the older commit
    assert status == 0 and "rollout=false" in output and "rollout=true" not in output, out
    assert f"main is at `{second[:7]}`, this run is for `{first[:7]}`: nothing was rolled out." in summary

    status, out, output, summary = run_step(guard, steps, cwd=checkout, COMMIT=second)  # and the run for the newer one
    assert status == 0 and "rollout=true" in output and summary == "", out
