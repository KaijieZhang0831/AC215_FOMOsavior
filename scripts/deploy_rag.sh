#!/usr/bin/env bash
# Deploy the retrieval service (src/rag, `rag serve`) to Cloud Run as fomo-rag-api. Run from the repo root.
#
#   scripts/deploy_rag.sh setup        once per project: enable APIs, image repository, the service account
#                                      fomo-rag-api runs as (bucket reader). Safe to run again.
#   scripts/deploy_rag.sh publish      pack the local vector store (data/vector_db, built by `rag index`) and upload
#                                      it to gs://<bucket>/rag/vector_db_<UTC time>.tar.gz
#   scripts/deploy_rag.sh deploy       build the image with Cloud Build and deploy it with the newest published
#                                      index (INDEX_URI=gs://... picks another); run it again to redeploy
#   scripts/deploy_rag.sh url          print the service URL
#   scripts/deploy_rag.sh connect      point agent-api at the service (FOMO_RETRIEVER=http)
#   scripts/deploy_rag.sh disconnect   put agent-api back on its keyword retriever (FOMO_RETRIEVER=corpus)
#
# The service has no vector_db/ mount on Cloud Run: at startup `rag serve` downloads the archive named by
# FOMO_RAG_INDEX_URI and unpacks it (rag/fetch_index.py). It logs one JSON line per request, which Cloud Logging
# parses (rag/logs.py). Credentials: the service account through Application Default Credentials; no key files.
# Needs gcloud logged in (`gcloud auth login`).
#
# `connect` changes what the public agent answers from. The keyword retriever reads the whole published corpus;
# this service reads only what was indexed. Connect it only once the published index covers the same corpus.
set -euo pipefail

PROJECT="${GCP_PROJECT:-$(gcloud config get-value project 2>/dev/null)}"
REGION="${REGION:-us-east1}"
REPO="${AR_REPO:-fomo}"
BUCKET="${FOMO_BUCKET:-gs://fomosavior-dvc-508704}"
SA="fomo-rag-api@$PROJECT.iam.gserviceaccount.com"
RAG_SVC=fomo-rag-api
AGENT_SVC=fomo-agent-api
TAG="${TAG:-$(git rev-parse --short HEAD)}"
IMAGES="$REGION-docker.pkg.dev/$PROJECT/$REPO"
VECTOR_DB="${VECTOR_DB:-data/vector_db}"
log() { echo "$(date -u '+%Y-%m-%d %H:%M:%S') $*"; }
url() { gcloud run services describe "$1" --region "$REGION" --project "$PROJECT" --format 'value(status.url)'; }

[ -n "$PROJECT" ] || { echo "set GCP_PROJECT or run: gcloud config set project <id>"; exit 1; }

case "${1:-}" in
  setup)
    gcloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com \
      logging.googleapis.com --project "$PROJECT"
    gcloud artifacts repositories describe "$REPO" --location "$REGION" --project "$PROJECT" >/dev/null 2>&1 ||
      gcloud artifacts repositories create "$REPO" --repository-format docker --location "$REGION" --project "$PROJECT"
    gcloud iam service-accounts describe "$SA" --project "$PROJECT" >/dev/null 2>&1 ||
      gcloud iam service-accounts create fomo-rag-api --display-name "FOMOsavior retrieval service (Cloud Run)" --project "$PROJECT"
    gcloud storage buckets add-iam-policy-binding "$BUCKET" --member "serviceAccount:$SA" --role roles/storage.objectViewer >/dev/null
    log "setup done: repository $IMAGES, service account $SA"
    ;;

  publish)
    [ -f "$VECTOR_DB/chroma.sqlite3" ] || { echo "no Chroma store in $VECTOR_DB: run \`docker compose run --rm rag index\` first"; exit 1; }
    NAME="vector_db_$(date -u +%Y%m%dT%H%M%SZ).tar.gz"
    TMP="$(mktemp -d)"
    tar -czf "$TMP/$NAME" -C "$(dirname "$VECTOR_DB")" "$(basename "$VECTOR_DB")"
    gcloud storage cp "$TMP/$NAME" "$BUCKET/rag/$NAME" --project "$PROJECT"
    rm -rf "$TMP"
    log "published $BUCKET/rag/$NAME"
    ;;

  deploy)
    # archive names end in a UTC timestamp, so the last one in sorted order is the newest
    INDEX_URI="${INDEX_URI:-$(gcloud storage ls "$BUCKET/rag/vector_db_*.tar.gz" --project "$PROJECT" 2>/dev/null | sort | tail -n 1)}"
    [ -n "$INDEX_URI" ] || { echo "no index under $BUCKET/rag/: run scripts/deploy_rag.sh publish first"; exit 1; }
    log "building $IMAGES/rag:$TAG"
    gcloud builds submit src/rag --tag "$IMAGES/rag:$TAG" --project "$PROJECT"
    log "deploying $RAG_SVC with $INDEX_URI"
    # 2Gi: Cloud Run keeps the unpacked store and the embedding model in memory (a container's files live there).
    # min 0: idle costs nothing; a cold start downloads the index and loads the model before taking requests.
    # Public like agent-api: it serves text from public READMEs and release notes, and agent-api calls it without
    # a token (HttpRetriever).
    gcloud run deploy "$RAG_SVC" --image "$IMAGES/rag:$TAG" --region "$REGION" --project "$PROJECT" \
      --service-account "$SA" --args serve,--host,0.0.0.0 --memory 2Gi --cpu 1 --cpu-boost \
      --min-instances 0 --max-instances 2 --concurrency 20 --timeout 60 --allow-unauthenticated \
      --set-env-vars "FOMO_RAG_INDEX_URI=$INDEX_URI,FOMO_CHROMA_PATH=/app/vector_db,FOMO_LOG_FORMAT=json,GCP_PROJECT=$PROJECT"
    log "rag-api: $(url "$RAG_SVC")"
    ;;

  url)
    echo "rag-api: $(url "$RAG_SVC")"
    ;;

  connect)
    RAG_URL="$(url "$RAG_SVC")"
    [ -n "$RAG_URL" ] || { echo "$RAG_SVC is not deployed: run scripts/deploy_rag.sh deploy first"; exit 1; }
    gcloud run services update "$AGENT_SVC" --region "$REGION" --project "$PROJECT" \
      --update-env-vars "FOMO_RETRIEVER=http,FOMO_RETRIEVER_URL=$RAG_URL" >/dev/null
    log "$AGENT_SVC now retrieves from $RAG_URL (GET /health on agent-api shows retriever: http)"
    ;;

  disconnect)
    gcloud run services update "$AGENT_SVC" --region "$REGION" --project "$PROJECT" \
      --update-env-vars "FOMO_RETRIEVER=corpus" --remove-env-vars "FOMO_RETRIEVER_URL" >/dev/null
    log "$AGENT_SVC is back on the keyword retriever"
    ;;

  *)
    sed -n '2,20p' "$0"; exit 1 ;;
esac
