"""Pulumi entry point: `pulumi preview` / `pulumi up` in this folder (scripts/deploy_gke.sh plan / deploy).

Everything is declared in fomo_infra/stack.py, so the tests can build the same resources with mocks."""
import pulumi

from fomo_infra.settings import Settings
from fomo_infra.stack import build

deployment = build(Settings.from_config())
for name, value in deployment.outputs.items():
    pulumi.export(name, value)
