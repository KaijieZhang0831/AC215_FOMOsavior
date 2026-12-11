"""Vertex AI pipeline (Kubeflow Pipelines v2): tuning data -> tuning job -> evaluation, every step tracked in W&B.

    python -m training pipeline compile                 write pipeline.yaml (no GCP calls)
    python -m training pipeline run [--no-cache] [...]  compile and submit it to Vertex AI Pipelines

    build_data ─► tune ─► evaluate_tuned      (answer step: the tuned endpoint)
    evaluate_deployed                          (the agent as deployed: LLM_MODEL writes the answers too)
    evaluate_base                              (answer step: the untuned base model)

Every step runs the training image (src/training/Dockerfile, pushed by scripts/run_pipeline.sh build), which
holds the training and agent code and the benchmark, and calls the same CLI as on a laptop:
  build_data  python -m training build  (from the committed split; the split itself is frozen, not rebuilt)
  tune        python -m training tune   (waits for the Vertex tuning job, logs it to W&B, outputs the endpoint)
  evaluate_*  python -m training evaluate --answer-model ...  (test split, rubric judge, W&B)
The two baseline evaluations do not depend on tuning, so they run while the tuning job runs; comparing
evaluate_tuned with evaluate_base shows what tuning changed, and with evaluate_deployed whether it beats
what is in production. Step outputs (tuning files, endpoint, reports) are kept as pipeline artifacts under
the pipeline root in GCS.

An evaluation step fails (exit code 3, evaluate.py) when the provider denies the model calls or none of them
succeeds, so the pipeline run ends as failed instead of reporting scores from a run that had no model.

The W&B key reaches the steps by name only (WANDB_API_KEY_SECRET, credentials.py), never as a parameter.
"""
# no `from __future__ import annotations`: KFP reads the component signatures as real types

import os
from pathlib import Path

PROJECT = os.environ.get("GCP_PROJECT", "ac215-508704")
REGION = os.environ.get("GCP_PIPELINE_LOCATION", "us-central1")
IMAGE = os.environ.get("TRAINING_IMAGE", f"us-east1-docker.pkg.dev/{PROJECT}/fomo/training:latest")
PIPELINE_ROOT = os.environ.get("PIPELINE_ROOT", "gs://fomosavior-dvc-508704/pipeline-root")
SECRET = os.environ.get("WANDB_API_KEY_SECRET", f"projects/{PROJECT}/secrets/wandb-api-key/versions/latest")
SERVICE_ACCOUNT = os.environ.get("PIPELINE_SERVICE_ACCOUNT", f"fomo-pipeline@{PROJECT}.iam.gserviceaccount.com")
NAME = "fomosavior-finetune"


def make_pipeline(image: str = IMAGE, project: str = PROJECT, secret: str = SECRET):
    """The pipeline function; the image and environment are fixed when it is compiled."""
    from kfp import dsl

    env = {"GCP_PROJECT": project, "WANDB_API_KEY_SECRET": secret, "WANDB_PROJECT": "fomosavior",
           "PYTHONUNBUFFERED": "1", "TRAINING_IMAGE": image}   # the tune step records which image (code) ran
    # another project's bucket (set when compiling; the defaults are the team bucket)
    env.update({k: os.environ[k] for k in ("TUNING_GCS_PREFIX", "FOMO_SERVING", "LLM_MODEL", "GCP_LOCATION")
                if os.environ.get(k)})

    def with_env(task, display_name: str):
        for k, v in env.items():
            task.set_env_variable(k, v)
        return task.set_display_name(display_name)

    @dsl.container_component
    def build_data(data: dsl.Output[dsl.Dataset]):
        return dsl.ContainerSpec(image=image, command=["python", "-m", "training", "build"],
                                 args=["--out", data.path])

    @dsl.container_component
    def tune(data: dsl.Input[dsl.Dataset], base_model: str, epochs: int, lr_multiplier: float,
             adapter_size: int, tuning_location: str, endpoint: dsl.OutputPath(str)):
        return dsl.ContainerSpec(image=image, command=["python", "-m", "training", "tune"],
                                 args=["--data-dir", data.path, "--base-model", base_model, "--epochs", epochs,
                                       "--lr-multiplier", lr_multiplier, "--adapter-size", adapter_size,
                                       "--location", tuning_location, "--endpoint-out", endpoint])

    @dsl.container_component
    def evaluate(answer_model: str, answer_location: str, report: dsl.Output[dsl.Artifact]):
        # an empty answer_model means the deployed setup: LLM_MODEL writes the answers too
        return dsl.ContainerSpec(image=image, command=["python", "-m", "training", "evaluate"],
                                 args=["--answer-model", answer_model, "--answer-location", answer_location,
                                       "--report-out", report.path])

    @dsl.pipeline(name=NAME, description="FOMOsavior answer-step fine-tuning: build data, tune Gemini on "
                                         "Vertex AI, evaluate tuned vs base vs deployed on the test split")
    def pipeline(base_model: str = "gemini-3.5-flash", epochs: int = 3, lr_multiplier: float = 1.0,
                 adapter_size: int = 4, tuning_location: str = "us"):
        data = with_env(build_data(), "build tuning data")
        tuned = with_env(tune(data=data.outputs["data"], base_model=base_model, epochs=epochs,
                              lr_multiplier=lr_multiplier, adapter_size=adapter_size,
                              tuning_location=tuning_location), "tune (Vertex AI)")
        tuned.set_caching_options(False)   # a cached step would report an old job as this run's result
        with_env(evaluate(answer_model="", answer_location=""), "evaluate deployed")
        with_env(evaluate(answer_model=base_model, answer_location=tuning_location), "evaluate base")
        with_env(evaluate(answer_model=tuned.outputs["endpoint"], answer_location=tuning_location),
                 "evaluate tuned")

    return pipeline


def compile_pipeline(out: Path, image: str = IMAGE) -> Path:
    from kfp import compiler
    out.parent.mkdir(parents=True, exist_ok=True)
    compiler.Compiler().compile(make_pipeline(image), str(out))
    return out


def submit(spec: Path, params: dict, cache: bool, service_account: str = SERVICE_ACCOUNT) -> str:
    from google.cloud import aiplatform
    aiplatform.init(project=PROJECT, location=REGION, staging_bucket=PIPELINE_ROOT)
    job = aiplatform.PipelineJob(display_name=NAME, template_path=str(spec), pipeline_root=PIPELINE_ROOT,
                                 parameter_values=params, enable_caching=cache)
    job.submit(service_account=service_account)
    return job._dashboard_uri()
