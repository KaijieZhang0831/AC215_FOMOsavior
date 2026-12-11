#!/usr/bin/env bash
# Fine-tuning on Vertex AI Pipelines (Milestone 3; src/training/training/pipeline.py). Run from the repo root.
#
#   scripts/run_pipeline.sh setup    once per project: enable APIs, create the pipeline service account
#                                    (Vertex AI user, bucket writer, W&B secret reader) and store
#                                    $WANDB_API_KEY in Secret Manager as wandb-api-key
#   scripts/run_pipeline.sh build    build the training image with Cloud Build and push it to Artifact Registry
#   scripts/run_pipeline.sh run      compile the pipeline for that image and submit it; prints the console link
#                                    (extra arguments go to `python -m training pipeline run`, e.g. --epochs 5)
#
# The run starts a Vertex AI tuning job and three benchmark evaluations with the LLM judge, so it costs money.
# Image repository: the one scripts/deploy_cloudrun.sh setup creates (fomo, us-east1). Credentials: your gcloud
# login to submit; the steps run as the pipeline service account. The W&B key is passed by secret name only.
set -euo pipefail

PROJECT="${GCP_PROJECT:-$(gcloud config get-value project 2>/dev/null)}"
REGION="${REGION:-us-east1}"            # Artifact Registry (same repository as Cloud Run)
REPO="${AR_REPO:-fomo}"
BUCKET="${FOMO_BUCKET:-gs://fomosavior-dvc-508704}"
SA_NAME=fomo-pipeline
SA="$SA_NAME@$PROJECT.iam.gserviceaccount.com"
SECRET=wandb-api-key
TAG="${TAG:-$(git rev-parse --short HEAD)}"
IMAGE="$REGION-docker.pkg.dev/$PROJECT/$REPO/training:$TAG"
log() { echo "$(date -u '+%Y-%m-%d %H:%M:%S') $*"; }

[ -n "$PROJECT" ] || { echo "set GCP_PROJECT or run: gcloud config set project <id>"; exit 1; }

case "${1:-}" in
  setup)
    gcloud services enable aiplatform.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com \
      secretmanager.googleapis.com --project "$PROJECT"
    gcloud iam service-accounts describe "$SA" --project "$PROJECT" >/dev/null 2>&1 ||
      gcloud iam service-accounts create "$SA_NAME" --display-name "FOMOsavior fine-tuning pipeline" --project "$PROJECT"
    gcloud projects add-iam-policy-binding "$PROJECT" --member "serviceAccount:$SA" --role roles/aiplatform.user --condition None >/dev/null
    # tuning files, pipeline artifacts and evaluation snapshots live in the project bucket
    gcloud storage buckets add-iam-policy-binding "$BUCKET" --member "serviceAccount:$SA" --role roles/storage.objectAdmin >/dev/null
    if ! gcloud secrets describe "$SECRET" --project "$PROJECT" >/dev/null 2>&1; then
      [ -n "${WANDB_API_KEY:-}" ] || { echo "set WANDB_API_KEY (from wandb.ai/authorize) to store it as $SECRET"; exit 1; }
      printf %s "$WANDB_API_KEY" | gcloud secrets create "$SECRET" --data-file=- --project "$PROJECT"
    fi
    gcloud secrets add-iam-policy-binding "$SECRET" --member "serviceAccount:$SA" \
      --role roles/secretmanager.secretAccessor --project "$PROJECT" >/dev/null
    log "setup done: service account $SA, secret $SECRET"
    ;;

  build)
    log "building $IMAGE"
    gcloud builds submit . --config src/training/cloudbuild.yaml --ignore-file src/training/.gcloudignore \
      --substitutions "_IMAGE=$IMAGE" --project "$PROJECT"
    log "built $IMAGE"
    ;;

  run)
    shift
    gcloud artifacts docker images describe "$IMAGE" --project "$PROJECT" >/dev/null 2>&1 ||
      { echo "$IMAGE not found: run scripts/run_pipeline.sh build first"; exit 1; }
    GCP_PROJECT="$PROJECT" PIPELINE_SERVICE_ACCOUNT="$SA" PIPELINE_ROOT="$BUCKET/pipeline-root" \
      TUNING_GCS_PREFIX="${TUNING_GCS_PREFIX:-$BUCKET/training}" FOMO_SERVING="${FOMO_SERVING:-$BUCKET/serving}" \
      WANDB_API_KEY_SECRET="projects/$PROJECT/secrets/$SECRET/versions/latest" \
      uv run --project src/training --group pipeline python -m training pipeline run --image "$IMAGE" "$@"
    ;;

  *)
    sed -n '2,13p' "$0"
    exit 1
    ;;
esac
