"""The Pulumi program built against mocks: nothing here talks to Google Cloud or to a Pulumi backend.

`deploy(settings)` runs fomo_infra.stack.build with Pulumi's mock monitor and returns every resource the
program declared, as (type, name, inputs) records, once all of them are registered.
"""
from __future__ import annotations

import asyncio
import shutil
from dataclasses import dataclass
from pathlib import Path

import pulumi
import pytest

from fomo_infra.settings import Settings

ROOT = Path(__file__).resolve().parents[2]           # the repository
REAL_KUBECTL = shutil.which("kubectl")               # renders the manifests (kubectl kustomize); no cluster needed
PROJECT = "demo-project-123"
NUMBER = "123456789012"


@dataclass(frozen=True)
class Declared:
    type: str
    name: str
    inputs: dict


class Recorder(pulumi.runtime.Mocks):
    def __init__(self, unique_id: str = "100000000000087654321") -> None:
        self.resources: list[Declared] = []
        self.unique_id = unique_id       # the 21 digits Google assigns to a service account when it is created

    def new_resource(self, args: pulumi.runtime.MockResourceArgs):
        self.resources.append(Declared(args.typ, args.name, dict(args.inputs)))
        outputs = dict(args.inputs)
        if args.typ == "gcp:serviceaccount/account:Account":   # what Google returns for a service account
            email = f"{args.inputs['accountId']}@{PROJECT}.iam.gserviceaccount.com"
            outputs.update(email=email, name=f"projects/{PROJECT}/serviceAccounts/{email}", uniqueId=self.unique_id)
        if args.typ == "gcp:iam/workloadIdentityPool:WorkloadIdentityPool":
            outputs["name"] = (f"projects/{NUMBER}/locations/global/workloadIdentityPools/"
                               f"{args.inputs['workloadIdentityPoolId']}")
        if args.typ == "gcp:iam/workloadIdentityPoolProvider:WorkloadIdentityPoolProvider":
            outputs["name"] = (f"projects/{NUMBER}/locations/global/workloadIdentityPools/"
                               f"{args.inputs['workloadIdentityPoolId']}/providers/"
                               f"{args.inputs['workloadIdentityPoolProviderId']}")
        return [f"{args.name}-id", outputs]

    def call(self, args: pulumi.runtime.MockCallArgs):
        return {}


def settings(**changes) -> Settings:
    base = dict(project=PROJECT, region="us-east1", cluster="fomo", namespace="fomo",
                data_bucket="demo-bucket", image_repository="fomo", vertex_access=False,
                github_repository="", deploy_branch="main")
    return Settings(**{**base, **changes})


@pytest.fixture(autouse=True)
def event_loop():
    """Pulumi's mock runtime works on "the current event loop"; since Python 3.14 there is none unless one
    is set, so every test gets a loop of its own."""
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    yield loop
    asyncio.set_event_loop(None)
    loop.close()


@pytest.fixture
def deploy():
    """deploy(settings) -> (resources declared, outputs as plain values). A second argument stands for a
    stack that is created anew: Google gives its service accounts other unique ids."""
    def run(s: Settings, unique_id: str = "100000000000087654321"):
        from fomo_infra.stack import build

        recorder = Recorder(unique_id)
        pulumi.runtime.set_mocks(recorder, project="fomosavior-gke", stack="test", preview=False)
        result: dict = {}

        @pulumi.runtime.test
        def program():
            deployment = build(s)
            urns = [r.urn for r in deployment.resources.values()]
            return pulumi.Output.all(urns, dict(deployment.outputs)).apply(
                lambda both: result.update(outputs=both[1]))

        program()
        return recorder.resources, result["outputs"]
    return run


def of_type(resources: list[Declared], suffix: str) -> list[Declared]:
    return [r for r in resources if r.type.endswith(suffix)]


def one(resources: list[Declared], name: str) -> Declared:
    found = [r for r in resources if r.name == name]
    assert len(found) == 1, f"{name}: {len(found)} resources ({sorted(r.name for r in resources)})"
    return found[0]
