#!/usr/bin/env bash
# Deploy agent-api and the frontend to Cloud Run (Milestone 3). Run from the repo root.
#
#   scripts/deploy_cloudrun.sh setup     once per project: enable APIs, create the image repository and the
#                                        service account agent-api runs as (Vertex AI user, bucket reader)
#   scripts/deploy_cloudrun.sh deploy    build both images with Cloud Build and deploy them; run it again to
#                                        redeploy after a code change (images are tagged with the git commit);
#                                        LLM_ANSWER_MODEL=projects/.../endpoints/<id> (+ GCP_ANSWER_LOCATION) in
#                                        the environment deploys agent-api with the tuned model writing answers;
#                                        FOMO_LLM=openai LLM_MODEL=<name> [OPENAI_BASE_URL=...] deploys it on an
#                                        OpenAI-compatible API instead of Gemini (e.g. OpenRouter), with the key
#                                        read from Secret Manager (OPENAI_KEY_SECRET, default openai-api-key)
#   scripts/deploy_cloudrun.sh refresh   start a new agent-api revision so it downloads the newest data version
#   scripts/deploy_cloudrun.sh urls      print the two service URLs
#
# agent-api has no data/ mount on Cloud Run: at startup `agent serve` copies the latest published version
# (fomo.duckdb, docs.jsonl.gz, hot.json) from gs://<bucket>/serving/ (FOMO_DATA_BUCKET, agent/fetch_data.py).
# It logs one JSON line per request, which Cloud Logging parses (agent/logs.py). Credentials: the service
# account through Application Default Credentials; no key files. Needs gcloud logged in (`gcloud auth login`).
set -euo pipefail

PROJECT="${GCP_PROJECT:-$(gcloud config get-value project 2>/dev/null)}"
REGION="${REGION:-us-east1}"
REPO="${AR_REPO:-fomo}"
BUCKET="${FOMO_BUCKET:-gs://fomosavior-dvc-508704}"
MODEL="${LLM_MODEL:-gemini-3.8-flash}"
LLM="${FOMO_LLM:-vertex}"                        # vertex (default) or openai; see agent/llm.py
OPENAI_SECRET="${OPENAI_KEY_SECRET:-openai-api-key}"
SA="fomo-agent-api@$PROJECT.iam.gserviceaccount.com"
AGENT_SVC=fomo-agent-api
FRONT_SVC=fomo-frontend
TAG="${TAG:-$(git rev-parse --short HEAD)}"
IMAGES="$REGION-docker.pkg.dev/$PROJECT/$REPO"
log() { echo "$(date -u '+%Y-%m-%d %H:%M:%S') $*"; }
url() { gcloud run services describe "$1" --region "$REGION" --project "$PROJECT" --format 'value(status.url)'; }

[ -n "$PROJECT" ] || { echo "set GCP_PROJECT or run: gcloud config set project <id>"; exit 1; }

case "${1:-}" in
  setup)
    gcloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com \
      aiplatform.googleapis.com logging.googleapis.com secretmanager.googleapis.com --project "$PROJECT"
    gcloud artifacts repositories describe "$REPO" --location "$REGION" --project "$PROJECT" >/dev/null 2>&1 ||
      gcloud artifacts repositories create "$REPO" --repository-format docker --location "$REGION" --project "$PROJECT"
    gcloud iam service-accounts describe "$SA" --project "$PROJECT" >/dev/null 2>&1 ||
      gcloud iam service-accounts create fomo-agent-api --display-name "FOMOsavior agent-api (Cloud Run)" --project "$PROJECT"
    gcloud projects add-iam-policy-binding "$PROJECT" --member "serviceAccount:$SA" --role roles/aiplatform.user --condition None >/dev/null
    gcloud storage buckets add-iam-policy-binding "$BUCKET" --member "serviceAccount:$SA" --role roles/storage.objectViewer >/dev/null
    log "setup done: repository $IMAGES, service account $SA"
    ;;

  deploy)
    log "building $IMAGES/agent:$TAG"
    gcloud builds submit src/agent --tag "$IMAGES/agent:$TAG" --project "$PROJECT"
    # retrieval: hybrid (keyword search plus the retrieval service, scripts/deploy_rag.sh) when that service is
    # deployed, so a redeploy does not silently disconnect it; FOMO_RETRIEVER=corpus in the environment forces
    # keyword search alone.
    RAG_URL="$(url fomo-rag-api 2>/dev/null || true)"
    RETRIEVER="${FOMO_RETRIEVER:-$([ -n "$RAG_URL" ] && echo hybrid || echo corpus)}"
    SECRETS=""
    if [ "$LLM" = "openai" ]; then
      # the key never goes into the image or the env flags: Cloud Run reads it from Secret Manager at start-up
      [ -n "${LLM_MODEL:-}" ] || { echo "FOMO_LLM=openai needs LLM_MODEL (the provider's model name)"; exit 1; }
      gcloud secrets describe "$OPENAI_SECRET" --project "$PROJECT" >/dev/null 2>&1 || {
        echo "no secret $OPENAI_SECRET; create it: printf %s \"\$KEY\" | gcloud secrets create $OPENAI_SECRET --data-file=-"
        exit 1; }
      gcloud secrets add-iam-policy-binding "$OPENAI_SECRET" --project "$PROJECT" --member "serviceAccount:$SA" \
        --role roles/secretmanager.secretAccessor --condition None >/dev/null
      SECRETS="OPENAI_API_KEY=$OPENAI_SECRET:latest"
    elif [ "$LLM" != "vertex" ]; then
      echo "FOMO_LLM=$LLM: deploy supports vertex or openai"; exit 1
    fi
    log "deploying $AGENT_SVC (retriever: $RETRIEVER, llm: $LLM $MODEL)"
    # max 1 instance: conversation memory lives in the process, and it caps Gemini cost.
    # min 0: idle costs nothing, and every cold start downloads the newest data version.
    # FOMO_FORWARDED_HOPS=1: Cloud Run appends the caller's address to X-Forwarded-For, so the request limits of
    # POST /ask (agent/ratelimit.py) count clients by its last entry. max-instances 1 keeps the limits in one process.
    # 4Gi: the keyword index over the full corpus takes about 1.2 GiB (91k documents, measured 2026-11-06),
    # and Cloud Run keeps the downloaded files in memory too; 2Gi left too little room as the corpus grows.
    gcloud run deploy "$AGENT_SVC" --image "$IMAGES/agent:$TAG" --region "$REGION" --project "$PROJECT" \
      --service-account "$SA" --args serve,--host,0.0.0.0 --memory 4Gi --cpu 1 --cpu-boost \
      --min-instances 0 --max-instances 1 --concurrency 20 --timeout 300 --allow-unauthenticated \
      ${SECRETS:+--set-secrets $SECRETS} \
      --set-env-vars "FOMO_LLM=$LLM,GCP_PROJECT=$PROJECT,GCP_LOCATION=global,LLM_MODEL=$MODEL,FOMO_RETRIEVER=$RETRIEVER${RAG_URL:+,FOMO_RETRIEVER_URL=$RAG_URL},FOMO_DATA_BUCKET=$BUCKET/serving,FOMO_DB_PATH=/app/data/fomo.duckdb,FOMO_CORPUS_DIR=/app/data,FOMO_LOG_FORMAT=json,FOMO_FORWARDED_HOPS=1${LLM_ANSWER_MODEL:+,LLM_ANSWER_MODEL=$LLM_ANSWER_MODEL}${GCP_ANSWER_LOCATION:+,GCP_ANSWER_LOCATION=$GCP_ANSWER_LOCATION}${OPENAI_BASE_URL:+,OPENAI_BASE_URL=$OPENAI_BASE_URL}"
    API_URL="$(url "$AGENT_SVC")"

    log "building $IMAGES/frontend:$TAG against $API_URL"
    gcloud builds submit src/frontend --config src/frontend/cloudbuild.yaml --project "$PROJECT" \
      --substitutions "_IMAGE=$IMAGES/frontend:$TAG,_VITE_API_URL=$API_URL"
    log "deploying $FRONT_SVC"
    gcloud run deploy "$FRONT_SVC" --image "$IMAGES/frontend:$TAG" --region "$REGION" --project "$PROJECT" \
      --port 80 --memory 256Mi --min-instances 0 --max-instances 2 --allow-unauthenticated
    FRONT_URL="$(url "$FRONT_SVC")"

    # only the deployed page may call the API from a browser
    gcloud run services update "$AGENT_SVC" --region "$REGION" --project "$PROJECT" \
      --update-env-vars "FOMO_CORS_ORIGINS=$FRONT_URL" >/dev/null
    log "agent-api: $API_URL   frontend: $FRONT_URL"
    ;;

  refresh)
    gcloud run services update "$AGENT_SVC" --region "$REGION" --project "$PROJECT" \
      --update-env-vars "FOMO_DATA_REFRESHED_AT=$(date -u +%Y%m%dT%H%M%SZ)"
    log "new revision started; it downloads $(gcloud storage cat "$BUCKET/serving/latest.json" | tr -d '\n ')"
    ;;

  urls)
    echo "agent-api: $(url "$AGENT_SVC")"
    echo "frontend:  $(url "$FRONT_SVC")"
    ;;

  *)
    sed -n '2,15p' "$0"; exit 1 ;;
esac
