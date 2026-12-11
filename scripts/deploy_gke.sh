#!/usr/bin/env bash
# Deploy the app to Kubernetes: a GKE Autopilot cluster (Milestone 5). Run from the repo root.
#
#   scripts/deploy_gke.sh setup     once per project: enable the APIs, create the cluster (about 10 minutes),
#                                   the image repository, the two Google service accounts and the Workload
#                                   Identity bindings that let the pods use them. Safe to run again.
#   scripts/deploy_gke.sh deploy    build the three images with Cloud Build (tagged with the git commit), apply
#                                   the manifests in k8s/ and wait until every pod is ready; prints the app's
#                                   address. Run it again to redeploy after a code change.
#                                   SKIP_BUILD=1 [TAG=<tag>] applies the manifests with images that exist.
#                                   FOMO_LLM=openai LLM_MODEL=<name> [OPENAI_BASE_URL=...] runs agent-api on an
#                                   OpenAI-compatible API instead of Gemini; the key is copied from Secret
#                                   Manager (OPENAI_KEY_SECRET, default openai-api-key) into a Kubernetes secret.
#   scripts/deploy_gke.sh url       print the app's address
#   scripts/deploy_gke.sh status    the pods, services and the Ingress
#   scripts/deploy_gke.sh scale N   run agent-api with N replicas and list its pods (the scaling demonstration)
#   scripts/deploy_gke.sh load [S]  send requests to GET /health for S seconds (default 60), 20 at a time, and
#                                   count the replies by status. Load for the scaling demonstration; it never
#                                   calls /ask, so it makes no model call.
#   scripts/deploy_gke.sh restart   start new agent-api and rag-api pods: they download the newest data
#   scripts/deploy_gke.sh render    print the manifests as `deploy` would apply them (needs no cluster)
#   scripts/deploy_gke.sh delete    delete the cluster and its load balancer, which ends their cost
#
# What runs where: k8s/README.md. The pods have no data mounts: agent-api downloads the newest published
# data version and rag-api the newest vector index from the bucket at start-up, as on Cloud Run. Credentials:
# Workload Identity, no key files. Needs gcloud (logged in) and kubectl.
set -euo pipefail

PROJECT="${GCP_PROJECT:-$(gcloud config get-value project 2>/dev/null || true)}"
REGION="${REGION:-us-east1}"
REPO="${AR_REPO:-fomo}"
BUCKET="${FOMO_BUCKET:-gs://fomosavior-dvc-508704}"
CLUSTER="${GKE_CLUSTER:-fomo}"
NS=fomo
MODEL="${LLM_MODEL:-gemini-3.8-flash}"
LLM="${FOMO_LLM:-vertex}"                        # vertex (default) or openai; see src/agent/agent/llm.py
OPENAI_SECRET="${OPENAI_KEY_SECRET:-openai-api-key}"
AGENT_SA="fomo-agent-api@$PROJECT.iam.gserviceaccount.com"
RAG_SA="fomo-rag-api@$PROJECT.iam.gserviceaccount.com"
TAG="${TAG:-$(git rev-parse --short HEAD)}"
IMAGES="$REGION-docker.pkg.dev/$PROJECT/$REPO"
MANIFESTS="namespace config rag-api agent-api frontend ingress"   # k8s/<name>.yaml, in the order they are applied
log() { echo "$(date -u '+%Y-%m-%d %H:%M:%S') $*"; }
k() { kubectl --namespace "$NS" "$@"; }
credentials() { gcloud container clusters get-credentials "$CLUSTER" --region "$REGION" --project "$PROJECT" >/dev/null; }
address() { k get ingress fomo -o jsonpath='{.status.loadBalancer.ingress[0].ip}' 2>/dev/null || true; }

[ -n "$PROJECT" ] || { echo "set GCP_PROJECT or run: gcloud config set project <id>"; exit 1; }

# the manifests with their __PLACEHOLDERS__ filled in. INDEX_URI must be set.
render() {
  for name in $MANIFESTS; do
    echo "---"
    cat "k8s/$name.yaml"
  done | sed -e "s|__PROJECT_ID__|$PROJECT|g" -e "s|__IMAGE_REPO__|$IMAGES|g" -e "s|__IMAGE_TAG__|$TAG|g" \
             -e "s|__DATA_BUCKET__|$BUCKET/serving|g" -e "s|__RAG_INDEX_URI__|$INDEX_URI|g" \
             -e "s|__LLM_PROVIDER__|$LLM|g" -e "s|__LLM_MODEL_NAME__|$MODEL|g" \
             -e "s|__OPENAI_URL__|${OPENAI_BASE_URL:-}|g"
}

# archive names end in a UTC timestamp, so the last one in sorted order is the newest (as in deploy_rag.sh)
newest_index() {
  gcloud storage ls "$BUCKET/rag/vector_db_*.tar.gz" --project "$PROJECT" 2>/dev/null | sort | tail -n 1
}

ensure_sa() {   # name, display name
  gcloud iam service-accounts describe "$1@$PROJECT.iam.gserviceaccount.com" --project "$PROJECT" >/dev/null 2>&1 ||
    gcloud iam service-accounts create "$1" --display-name "$2" --project "$PROJECT"
}

case "${1:-}" in
  setup)
    gcloud services enable container.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com \
      aiplatform.googleapis.com logging.googleapis.com secretmanager.googleapis.com --project "$PROJECT"
    gcloud artifacts repositories describe "$REPO" --location "$REGION" --project "$PROJECT" >/dev/null 2>&1 ||
      gcloud artifacts repositories create "$REPO" --repository-format docker --location "$REGION" --project "$PROJECT"

    # the same Google service accounts as on Cloud Run (deploy_cloudrun.sh, deploy_rag.sh)
    ensure_sa fomo-agent-api "FOMOsavior agent-api"
    ensure_sa fomo-rag-api "FOMOsavior retrieval service"
    gcloud projects add-iam-policy-binding "$PROJECT" --member "serviceAccount:$AGENT_SA" --role roles/aiplatform.user --condition None >/dev/null
    for sa in "$AGENT_SA" "$RAG_SA"; do
      gcloud storage buckets add-iam-policy-binding "$BUCKET" --member "serviceAccount:$sa" --role roles/storage.objectViewer >/dev/null
    done

    if ! gcloud container clusters describe "$CLUSTER" --region "$REGION" --project "$PROJECT" >/dev/null 2>&1; then
      log "creating the Autopilot cluster $CLUSTER in $REGION (about 10 minutes)"
      gcloud container clusters create-auto "$CLUSTER" --region "$REGION" --project "$PROJECT"
    fi
    credentials

    # Workload Identity: the Kubernetes service account <namespace>/<name> may act as the Google service account
    gcloud iam service-accounts add-iam-policy-binding "$AGENT_SA" --project "$PROJECT" --role roles/iam.workloadIdentityUser \
      --member "serviceAccount:$PROJECT.svc.id.goog[$NS/agent-api]" --condition None >/dev/null
    gcloud iam service-accounts add-iam-policy-binding "$RAG_SA" --project "$PROJECT" --role roles/iam.workloadIdentityUser \
      --member "serviceAccount:$PROJECT.svc.id.goog[$NS/rag-api]" --condition None >/dev/null
    # the cluster's nodes pull the images as the project's default compute service account
    NUMBER="$(gcloud projects describe "$PROJECT" --format 'value(projectNumber)')"
    gcloud artifacts repositories add-iam-policy-binding "$REPO" --location "$REGION" --project "$PROJECT" \
      --member "serviceAccount:$NUMBER-compute@developer.gserviceaccount.com" --role roles/artifactregistry.reader >/dev/null
    log "setup done: cluster $CLUSTER, repository $IMAGES. Next: scripts/deploy_gke.sh deploy"
    ;;

  deploy)
    credentials
    INDEX_URI="${INDEX_URI:-$(newest_index)}"
    [ -n "$INDEX_URI" ] || { echo "no index under $BUCKET/rag/: run scripts/deploy_rag.sh publish or index-job first"; exit 1; }
    if [ "$LLM" = "openai" ]; then
      [ -n "${LLM_MODEL:-}" ] || { echo "FOMO_LLM=openai needs LLM_MODEL (the provider's model name)"; exit 1; }
    elif [ "$LLM" != "vertex" ]; then
      echo "FOMO_LLM=$LLM: deploy supports vertex or openai"; exit 1
    fi

    if [ -z "${SKIP_BUILD:-}" ]; then
      log "building $IMAGES/agent:$TAG"
      gcloud builds submit src/agent --tag "$IMAGES/agent:$TAG" --project "$PROJECT"
      log "building $IMAGES/rag:$TAG"
      gcloud builds submit src/rag --tag "$IMAGES/rag:$TAG" --project "$PROJECT"
      # VITE_API_URL=/ : the page calls /ask on its own address, and the Ingress routes it to agent-api
      log "building $IMAGES/frontend:$TAG"
      gcloud builds submit src/frontend --config src/frontend/cloudbuild.yaml --project "$PROJECT" \
        --substitutions "_IMAGE=$IMAGES/frontend:$TAG,_VITE_API_URL=/"
    fi

    kubectl apply -f k8s/namespace.yaml
    if [ "$LLM" = "openai" ]; then
      # the key goes from Secret Manager into a Kubernetes secret without touching the disk or the command line
      gcloud secrets versions access latest --secret "$OPENAI_SECRET" --project "$PROJECT" |
        k create secret generic llm-keys --from-file=openai-api-key=/dev/stdin --dry-run=client -o yaml | kubectl apply -f -
    fi
    log "applying k8s/ (images $TAG, llm: $LLM $MODEL, index: $INDEX_URI)"
    render | kubectl apply -f -

    # rag-api downloads the index and agent-api the data before they are ready
    k rollout status deployment/frontend --timeout 5m
    k rollout status deployment/rag-api --timeout 15m
    k rollout status deployment/agent-api --timeout 10m

    log "waiting for the load balancer's address"
    IP=""
    for _ in $(seq 1 90); do
      IP="$(address)"
      [ -n "$IP" ] && break
      sleep 10
    done
    [ -n "$IP" ] || { echo "the Ingress has no address yet: check scripts/deploy_gke.sh status in a few minutes"; exit 1; }
    log "app: http://$IP   API status: http://$IP/health   (a new load balancer takes a few more minutes to answer)"
    ;;

  url)
    credentials
    IP="$(address)"
    [ -n "$IP" ] && echo "http://$IP" || { echo "the Ingress has no address (yet)"; exit 1; }
    ;;

  status)
    credentials
    k get deployments,pods,services,ingress -o wide
    ;;

  scale)
    [[ "${2:-}" =~ ^[0-9]+$ ]] || { echo "usage: scripts/deploy_gke.sh scale <replicas>"; exit 1; }
    credentials
    log "before:"; k get pods -l app=agent-api
    k scale deployment/agent-api --replicas "$2"
    k rollout status deployment/agent-api --timeout 10m
    log "after:"; k get pods -l app=agent-api -o wide
    ;;

  load)
    SECONDS_TO_RUN="${2:-60}"
    [[ "$SECONDS_TO_RUN" =~ ^[0-9]+$ ]] || { echo "usage: scripts/deploy_gke.sh load [seconds]"; exit 1; }
    credentials
    IP="$(address)"
    [ -n "$IP" ] || { echo "the Ingress has no address (yet)"; exit 1; }
    log "GET http://$IP/health for $SECONDS_TO_RUN s, 20 requests at a time (no model call)"
    END=$(( $(date +%s) + SECONDS_TO_RUN ))
    while [ "$(date +%s)" -lt "$END" ]; do
      seq 1 200 | xargs -P 20 -I{} curl -s -o /dev/null -m 10 -w '%{http_code}\n' "http://$IP/health"
    done | sort | uniq -c | sed 's/^ *\([0-9]*\) \(.*\)$/status \2: \1 replies/'
    ;;

  restart)
    credentials
    k rollout restart deployment/rag-api deployment/agent-api
    k rollout status deployment/rag-api --timeout 15m
    k rollout status deployment/agent-api --timeout 10m
    ;;

  render)
    INDEX_URI="${INDEX_URI:-gs://<bucket>/rag/<newest vector_db archive>}"
    render
    ;;

  delete)
    # gcloud asks for confirmation; the load balancer is removed with the Ingress first, so nothing is left behind
    credentials && kubectl delete namespace "$NS" --ignore-not-found --timeout 10m || true
    gcloud container clusters delete "$CLUSTER" --region "$REGION" --project "$PROJECT"
    ;;

  *)
    sed -n '2,25p' "$0"; exit 1 ;;
esac
