"""The W&B key inside Vertex AI pipeline steps.

On a laptop WANDB_API_KEY comes from the shell or .env. A pipeline step has neither, and passing the key
as a pipeline parameter would show it in the Vertex console, so the step gets the secret's name instead
(WANDB_API_KEY_SECRET, e.g. projects/ac215-508704/secrets/wandb-api-key/versions/latest) and reads it from
Secret Manager with the pipeline's service account. The key is put in the environment only, never printed.
"""
from __future__ import annotations

import os


def load_wandb_key() -> None:
    if os.environ.get("WANDB_API_KEY") or not os.environ.get("WANDB_API_KEY_SECRET"):
        return
    from google.cloud import secretmanager
    resp = secretmanager.SecretManagerServiceClient().access_secret_version(name=os.environ["WANDB_API_KEY_SECRET"])
    os.environ["WANDB_API_KEY"] = resp.payload.data.decode().strip()
