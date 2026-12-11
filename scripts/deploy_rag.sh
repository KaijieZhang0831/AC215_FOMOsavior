#!/usr/bin/env bash
# Deploy the retrieval service (src/rag, `rag serve`) to Cloud Run as fomo-rag-api. Run from the repo root.
#
#   scripts/deploy_rag.sh setup        once per project: enable APIs, image repository, the service account
#                                      fomo-rag-api runs as (bucket reader). Safe to run again.
#   scripts/deploy_rag.sh publish      pack the local vector store (data/vector_db, built by `rag index`) and upload
#                                      it to gs://<bucket>/rag/vector_db_<UTC time>.tar.gz
#   scripts/deploy_rag.sh index-job    build the index in the cloud: a Cloud Run job (fomo-rag-index) downloads the
#                                      published corpus, indexes every README and HN story plus each repository's
#                                      LATEST_RELEASES (default 10) newest release notes, checks the result and uploads
#                                      gs://<bucket>/rag/vector_db_<UTC time>.tar.gz with a manifest. Takes hours and
#                                      needs no terminal: it returns as soon as the job has started.
#   scripts/deploy_rag.sh deploy       build the image with Cloud Build and deploy it with the newest published
#                                      index (INDEX_URI=gs://... picks another); run it again to redeploy.
#                                      NO_TRAFFIC=1 deploys the new revision under the tag "candidate" without
#                                      sending it traffic, so it can be checked first (its URL is printed).
#   scripts/deploy_rag.sh url          print the service URL
#   scripts/deploy_rag.sh promote      send all traffic to the newest revision and keep one instance warm
#   scripts/deploy_rag.sh connect      build agent-api from this checkout and deploy it with hybrid retrieval:
#                                      keyword search plus this service (FOMO_RETRIEVER=hybrid)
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
INDEX_JOB=fomo-rag-index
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

  index-job)
    # the corpus the deployed agent reads: serving/latest.json names the current data version's folder
    CORPUS_URI="${CORPUS_URI:-$(gcloud storage cat "$BUCKET/serving/latest.json" --project "$PROJECT" |
      python3 -c 'import json, sys; print(json.load(sys.stdin)["prefix"])')/docs.jsonl.gz}"
    LATEST_RELEASES="${LATEST_RELEASES:-10}"
    # objectCreator can add objects but not replace or delete them: a run can never overwrite a published index
    gcloud storage buckets add-iam-policy-binding "$BUCKET" --member "serviceAccount:$SA" --role roles/storage.objectCreator >/dev/null
    log "building $IMAGES/rag:$TAG"
    gcloud builds submit src/rag --tag "$IMAGES/rag:$TAG" --project "$PROJECT"
    # 8 CPUs: embedding is the whole cost (about 17 chunks/s on 4 CPUs). 16Gi: the store, the archive and the corpus
    # are files in the container's memory. 4h: the default task timeout is 10 minutes. No retries: a failed run
    # uploads nothing, and a second attempt should be a decision, not a default.
    gcloud run jobs deploy "$INDEX_JOB" --image "$IMAGES/rag:$TAG" --region "$REGION" --project "$PROJECT" \
      --service-account "$SA" --cpu 8 --memory 16Gi --task-timeout 4h --max-retries 0 \
      --args "publish-index,--corpus,$CORPUS_URI,--dest,$BUCKET/rag,--latest-releases,$LATEST_RELEASES" \
      --set-env-vars "FOMO_LOG_FORMAT=json,GCP_PROJECT=$PROJECT,FOMO_CODE_VERSION=$TAG"
    gcloud run jobs execute "$INDEX_JOB" --region "$REGION" --project "$PROJECT" --async
    log "started $INDEX_JOB on $CORPUS_URI (latest $LATEST_RELEASES release notes per repository)"
    log "progress: gcloud run jobs executions list --job $INDEX_JOB --region $REGION --project $PROJECT"
    ;;

  deploy)
    # archive names end in a UTC timestamp, so the last one in sorted order is the newest
    INDEX_URI="${INDEX_URI:-$(gcloud storage ls "$BUCKET/rag/vector_db_*.tar.gz" --project "$PROJECT" 2>/dev/null | sort | tail -n 1)}"
    [ -n "$INDEX_URI" ] || { echo "no index under $BUCKET/rag/: run scripts/deploy_rag.sh publish first"; exit 1; }
    log "building $IMAGES/rag:$TAG"
    gcloud builds submit src/rag --tag "$IMAGES/rag:$TAG" --project "$PROJECT"
    log "deploying $RAG_SVC with $INDEX_URI"
    # 4Gi: Cloud Run keeps the unpacked store and the embedding model in memory (a container's files live there);
    # the index with 10 release notes per repository is about 1.4 GB on disk. 4Gi is the most 1 CPU allows.
    # min 0: idle costs nothing; a cold start downloads the index and loads the model before taking requests.
    # Public like agent-api: it serves text from public READMEs and release notes, and agent-api calls it without
    # a token (HttpRetriever).
    gcloud run deploy "$RAG_SVC" --image "$IMAGES/rag:$TAG" --region "$REGION" --project "$PROJECT" \
      --service-account "$SA" --args serve,--host,0.0.0.0 --memory 4Gi --cpu 1 --cpu-boost \
      --min-instances 0 --max-instances 2 --concurrency 20 --timeout 60 --allow-unauthenticated \
      ${NO_TRAFFIC:+--no-traffic --tag candidate} \
      --set-env-vars "FOMO_RAG_INDEX_URI=$INDEX_URI,FOMO_CHROMA_PATH=/app/vector_db,FOMO_LOG_FORMAT=json,GCP_PROJECT=$PROJECT"
    log "rag-api: $(url "$RAG_SVC")"
    ;;

  url)
    echo "rag-api: $(url "$RAG_SVC")"
    ;;

  promote)
    # min 1: the agent waits 10 s for retrieval and a cold start (index download) takes longer. One warm instance
    # is what keeps the vector side of hybrid retrieval available; without it the agent falls back to keyword.
    gcloud run services update-traffic "$RAG_SVC" --to-latest --region "$REGION" --project "$PROJECT" >/dev/null
    gcloud run services update "$RAG_SVC" --min-instances 1 --region "$REGION" --project "$PROJECT" >/dev/null
    log "$RAG_SVC: all traffic on the newest revision, one instance kept warm ($(url "$RAG_SVC"))"
    ;;

  connect)
    RAG_URL="$(url "$RAG_SVC")"
    [ -n "$RAG_URL" ] || { echo "$RAG_SVC is not deployed: run scripts/deploy_rag.sh deploy first"; exit 1; }
    # the agent image must contain HybridRetriever, so build it from this checkout; every other setting of the
    # service (model, data bucket, CORS) is kept. Roll back with `disconnect`.
    log "building $IMAGES/agent:$TAG"
    gcloud builds submit src/agent --tag "$IMAGES/agent:$TAG" --project "$PROJECT"
    gcloud run services update "$AGENT_SVC" --image "$IMAGES/agent:$TAG" --region "$REGION" --project "$PROJECT" \
      --update-env-vars "FOMO_RETRIEVER=hybrid,FOMO_RETRIEVER_URL=$RAG_URL" >/dev/null
    log "$AGENT_SVC now retrieves with keyword search plus $RAG_URL (GET /health on agent-api shows retriever: hybrid)"
    ;;

  disconnect)
    gcloud run services update "$AGENT_SVC" --region "$REGION" --project "$PROJECT" \
      --update-env-vars "FOMO_RETRIEVER=corpus" >/dev/null
    log "$AGENT_SVC is back on the keyword retriever"
    ;;

  *)
    sed -n '2,20p' "$0"; exit 1 ;;
esac
