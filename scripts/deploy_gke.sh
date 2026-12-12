#!/usr/bin/env bash
# Deploy the app to Kubernetes on Google Cloud (GKE Autopilot, Milestone 5). One command, run from anywhere
# in the repo; what it deploys is infra/ (Pulumi: the cluster and its identities) and k8s/overlays/gke.
#
#   scripts/deploy_gke.sh check        READ-ONLY. Is everything a deployment needs in place: tools, login, the
#                                      right project, billing, APIs, the image repository, and the data and
#                                      the vector index the pods download? Creates and changes nothing.
#   scripts/deploy_gke.sh plan         READ-ONLY. `check`, then what `deploy` would do: the infrastructure
#                                      (pulumi preview), the images to build, the Kubernetes objects.
#   scripts/deploy_gke.sh deploy       `check`, then everything in order: infrastructure, images (tagged with
#                                      the git commit), manifests, wait for every pod, verify, print the
#                                      address. Asks for the project id first: IT CREATES RESOURCES THAT COST
#                                      MONEY. Run it again after a change; it creates nothing twice.
#   scripts/deploy_gke.sh rollout      the part of `deploy` after the infrastructure: images, manifests, wait,
#                                      verify; a rollout that fails is undone. What the deploy workflow runs.
#   scripts/deploy_gke.sh verify       the checks a deployment ends with. Asks one question only while the
#                                      cluster runs the fake LLM; with a real model it asks nothing.
#   scripts/deploy_gke.sh llm          which model answers on the cluster (new clusters: the offline fake LLM)
#   scripts/deploy_gke.sh llm fake     back to the fake LLM at once: the switch that stops every model call
#   scripts/deploy_gke.sh llm vertex   Gemini on Vertex AI. Only for the team's model owner, only after the
#                                      agent's identity was given access (infra/Pulumi.gke.yaml), and it asks.
#   scripts/deploy_gke.sh status       deployments, pods, services, the model setting and the address
#   scripts/deploy_gke.sh url          the app's address
#   scripts/deploy_gke.sh scale N      run the frontend with N replicas and list its pods
#   scripts/deploy_gke.sh scale-demo   the scaling demonstration: N -> N+2 -> N frontend replicas while
#                                      requests to GET /healthz keep running (never /api/ask: no model call)
#   scripts/deploy_gke.sh restart      new agent-api and rag-api pods: they download the newest data
#   scripts/deploy_gke.sh render       print the manifests as `deploy` applies them (needs no cluster)
#   scripts/deploy_gke.sh destroy      delete the app from the cluster and the infrastructure `deploy` created
#                                      (scripts/destroy_gke.sh is the same). Asks first. The bucket, the
#                                      images and the Cloud Run services of Milestone 4 are never touched.
#
# Safe by construction (details: docs/deployment.md):
#   - no arguments, check, plan, render, status, url and verify create nothing;
#   - the project is the one in infra/Pulumi.gke.yaml: if gcloud is set to another one, or GCP_PROJECT names
#     another one, the script stops before its first request;
#   - a new cluster runs FOMO_LLM=fake. Neither `deploy` nor `rollout` nor a merge to main changes that
#     setting once it exists; `llm` is the only command that does;
#   - a reply from Google that names a policy or a suspension stops the script at once. Nothing is retried.
#
# Needs gcloud (logged in: `gcloud auth login` and, for plan/deploy/destroy, `gcloud auth application-default
# login`), its gke-gcloud-auth-plugin, kubectl, git and curl; plan, deploy and destroy also need pulumi and uv.
# Settings in the environment: TAG (image tag, default the git commit; the tag of another commit rolls out
# that commit's images if they exist and builds nothing), BUILD=cloudbuild|docker (where the images are
# built; default cloudbuild), ALLOW_DIRTY=1 (deploy or roll out with uncommitted changes), FOMO_CONFIRM
# (the word a command asks for, where there is no terminal), FOMO_ROUTE_WAIT (seconds `verify` waits for
# agent-api to reach rag-api before it judges; default 60).
set -euo pipefail
cd "$(dirname "$0")/.."
. scripts/k8s_checks.sh
export CLOUDSDK_CORE_DISABLE_PROMPTS=1      # gcloud never asks (for example to enable an API): it fails instead

# ---- the deployment's names: infra/Pulumi.gke.yaml is the one place they are set --------------------------
STACK=gke
STACK_FILE=infra/Pulumi.$STACK.yaml
OVERLAY=k8s/overlays/gke
setting() { sed -n "s/^  $1: *\"\{0,1\}\([^\"# ]*\)\"\{0,1\}.*/\1/p" "$STACK_FILE" | head -n 1; }
PROJECT="$(setting gcp:project)"
REGION="$(setting gcp:region)"
CLUSTER="$(setting fomosavior-gke:cluster)"
NS="$(setting fomosavior-gke:namespace)"
REPO="$(setting fomosavior-gke:imageRepository)"
VERTEX_ACCESS="$(setting fomosavior-gke:vertexAccess)"
IMAGES="$REGION-docker.pkg.dev/$PROJECT/$REPO"
CONTEXT="gke_${PROJECT}_${REGION}_${CLUSTER}"
STATE_BUCKET="gs://$PROJECT-pulumi-state"
AGENT_SA="fomo-gke-agent@$PROJECT.iam.gserviceaccount.com"
DATA_PREFIX="$(sed -n 's/^FOMO_DATA_BUCKET=//p' "$OVERLAY/agent-api.env")"     # gs://<bucket>/serving
INDEX_URI="$(sed -n 's/^FOMO_RAG_INDEX_URI=//p' "$OVERLAY/rag-api.env")"       # gs://<bucket>/rag/<archive>
BUILD="${BUILD:-cloudbuild}"
HEAD_TAG="$(git rev-parse --short HEAD 2>/dev/null || true)"     # the commit that is checked out
TAG="${TAG:-$HEAD_TAG}"

log() { echo "$(date -u '+%Y-%m-%d %H:%M:%S') $*"; }
die() { echo "$*" >&2; exit 1; }
k() { kubectl --context "$CONTEXT" --namespace "$NS" "$@"; }
have() { command -v "$1" >/dev/null 2>&1; }

for value in "$PROJECT" "$REGION" "$CLUSTER" "$NS" "$REPO" "$DATA_PREFIX" "$INDEX_URI"; do
  [ -n "$value" ] || die "a setting is missing in $STACK_FILE or $OVERLAY/*.env: nothing was done"
done

# ---- gcloud, with one rule: a refusal that names a policy or a suspension ends the script ------------------
ERR="$(mktemp)"; OUT="$(mktemp)"
trap 'rm -f "$ERR" "$OUT"' EXIT
policy_stop() {
  # The wording Google has used for this project (a suspended consumer; "Request rejected in accordance with
  # our terms of use and policies") and for a disabled account or billing account. Kept narrow: a missing
  # permission is an ordinary failure, and a build log that happens to say "violates" must not end a deployment.
  grep -q -i -E 'CONSUMER_SUSPENDED|has been suspended|accordance with our terms of use|terms of use and polic|ACCOUNT_DISABLED|account has been disabled|billing account[^.]*(is|has been) (disabled|closed|suspended)' "$ERR" || return 0
  cat "$ERR" >&2
  cat >&2 <<EOF

STOP: Google refused this request for a policy reason (the message above).
Nothing is retried and nothing else is tried. Do not switch project, account, region, provider or
credentials to get around it: tell the team, and wait for Google's answer (docs/deployment.md).
EOF
  exit 3
}
gc() {      # gcloud; its error text is shown when it fails
  local code=0
  gcloud "$@" 2> "$ERR" || code=$?
  policy_stop
  [ "$code" -eq 0 ] || cat "$ERR" >&2
  return "$code"
}
gcq() {     # gcloud for a question whose answer may be "no": an ordinary failure is quiet
  local code=0
  gcloud "$@" 2> "$ERR" || code=$?
  policy_stop
  return "$code"
}
gcs() {     # gcloud for a long step: its output is shown while it runs
  local code=0
  gcloud "$@" 2>&1 | tee "$ERR" || code=$?
  policy_stop
  return "$code"
}
ask() {     # ask VARIABLE gcloud-arguments...: the command's output in VARIABLE; fails when the command fails
  local __name="$1" __code=0; shift
  gcq "$@" > "$OUT" || __code=$?
  # gcloud on Windows ends its lines with CR LF; a CR left on a name would make the next command ask for
  # something that does not exist
  printf -v "$__name" '%s' "$(tr -d '\r' < "$OUT")"
  return "$__code"
}

# ---- the right project, or nothing -----------------------------------------------------------------------
require_project() {
  have gcloud || die "gcloud is not installed: https://cloud.google.com/sdk/docs/install"
  if [ -n "${GCP_PROJECT:-}" ] && [ "$GCP_PROJECT" != "$PROJECT" ]; then
    echo "GCP_PROJECT is $GCP_PROJECT, but this deployment is for $PROJECT ($STACK_FILE)." >&2
    echo "Nothing was done. To deploy somewhere else, change $STACK_FILE and $OVERLAY in a reviewed commit." >&2
    exit 2
  fi
  local active
  active="$(gcloud config get-value project 2>/dev/null | tr -d '\r' || true)"   # (CR: gcloud on Windows, also from WSL)
  if [ "$active" != "$PROJECT" ]; then
    echo "gcloud is set to project '${active:-none}', but this deployment is for $PROJECT ($STACK_FILE)." >&2
    echo "Nothing was done. If $PROJECT is what you mean: gcloud config set project $PROJECT" >&2
    exit 2
  fi
}

confirm() {   # confirm WORD QUESTION: goes on only when WORD is typed (or FOMO_CONFIRM holds it)
  local word="$1" answer=""
  [ "${FOMO_CONFIRM:-}" = "$word" ] && return 0
  if [ -t 0 ]; then
    read -r -p "$2 Type $word to go on: " answer
    [ "$answer" = "$word" ] && return 0
  fi
  echo "Not confirmed: nothing was changed. (Without a terminal, set FOMO_CONFIRM=$word.)" >&2
  exit 1
}

# ---- pulumi: the program in infra/, state in the project's bucket, no secrets ------------------------------
# The state is in $STATE_BUCKET and nowhere else. A PULUMI_BACKEND_URL or a passphrase exported in the caller's
# shell is not used: with someone's own backend, `deploy` would record the cluster where neither the team nor
# a later `destroy` finds it. Only `plan` sets SCRATCH_STATE, to preview a first deployment against nothing.
SCRATCH_STATE=""
pu() {
  ( cd infra && unset PULUMI_CONFIG_PASSPHRASE_FILE &&
      PULUMI_BACKEND_URL="${SCRATCH_STATE:-$STATE_BUCKET}" PULUMI_CONFIG_PASSPHRASE="" PULUMI_SKIP_UPDATE_CHECK=1 pulumi "$@" )
}
have_adc() {   # Application Default Credentials, which Pulumi's Google provider signs in with
  local f
  for f in "${GOOGLE_APPLICATION_CREDENTIALS:-}" "${CLOUDSDK_CONFIG:-$HOME/.config/gcloud}/application_default_credentials.json" \
           "${APPDATA:-/nonexistent}/gcloud/application_default_credentials.json"; do
    [ -n "$f" ] && [ -f "$f" ] && return 0
  done
  return 1
}

# ---- is it there? Three answers, not two -------------------------------------------------------------------
# 0: yes. 1: Google answered that it does not exist. 2: there was no answer (no login, no network, no
# permission); the error text is in $ERR. Whoever is about to create, preview or delete must not take 2 for 1:
# `destroy` would delete the cluster without its namespace and leave the load balancer behind, and `plan`
# would present a deployment that exists as a first one.
answered_absent() { grep -q -i -E 'code=404|NOT_FOUND|not found' "$ERR"; }
# an API that was never switched on: Google's answer is a 403, and what was asked about cannot exist
answered_api_off() { grep -q -i -E 'SERVICE_DISABLED|API has not been used in project|API \[[a-z.]+\] not enabled' "$ERR"; }
cluster_exists() {     # on 0 the cluster's status is in $OUT
  local code=0
  gcq container clusters describe "$CLUSTER" --region "$REGION" --project "$PROJECT" --format 'value(status)' > "$OUT" || code=$?
  [ "$code" -eq 0 ] && return 0
  if answered_absent || answered_api_off; then return 1; fi
  return 2
}
state_bucket_exists() {
  local code=0
  gcq storage buckets describe "$STATE_BUCKET" --format 'value(name)' > /dev/null || code=$?
  [ "$code" -eq 0 ] && return 0
  if answered_absent; then return 1; fi
  return 2
}
cannot_tell() {        # cannot_tell WHAT: show Google's error and stop
  cat "$ERR" >&2
  die "cannot tell whether $1 exists (the error above). Nothing was changed: fix that, then run this again."
}

# ---- kubernetes --------------------------------------------------------------------------------------------
credentials() {
  have gke-gcloud-auth-plugin || die "gke-gcloud-auth-plugin is not installed: gcloud components install gke-gcloud-auth-plugin"
  gc container clusters get-credentials "$CLUSTER" --region "$REGION" --project "$PROJECT" >/dev/null
}
render() {   # the manifests of k8s/overlays/gke with the image tag in place of GIT_SHA
  [ -n "$TAG" ] || die "no image tag: set TAG, or run inside the git checkout"
  kubectl kustomize "$OVERLAY" | sed "s|:GIT_SHA\$|:$TAG|"
}
llm_mode() { k get configmap agent-llm -o 'jsonpath={.data.FOMO_LLM}' 2>/dev/null || true; }
address() { k get service frontend -o 'jsonpath={.status.loadBalancer.ingress[0].ip}' 2>/dev/null || true; }
need_address() {
  IP="$(address)"
  [ -n "$IP" ] || die "the frontend Service has no address (yet): scripts/deploy_gke.sh status"
  BASE="http://$IP"
}

# ---- check: read-only ------------------------------------------------------------------------------------
PROBLEMS=0
ok() { echo "ok    $*"; }
bad() { echo "FAIL  $*"; PROBLEMS=$((PROBLEMS + 1)); }
note() { echo "note  $*"; }

check_all() {   # check_all infra|rollout: `rollout` leaves out what only the infrastructure step needs
  local scope="$1" tool value list missing api found
  echo "== tools"
  for tool in gcloud kubectl git curl; do
    if have "$tool"; then ok "$tool"; else bad "$tool is not installed"; fi
  done
  if have gke-gcloud-auth-plugin; then ok "gke-gcloud-auth-plugin"
  else bad "gke-gcloud-auth-plugin is not installed (kubectl needs it for GKE): gcloud components install gke-gcloud-auth-plugin"; fi
  if [ "$scope" = infra ]; then
    for tool in pulumi uv; do
      if have "$tool"; then ok "$tool"; else bad "$tool is not installed (the infrastructure step needs it)"; fi
    done
    if have_adc; then ok "Application Default Credentials are present (Pulumi signs in with them)"
    else bad "no Application Default Credentials: gcloud auth application-default login"; fi
  fi
  if [ "$BUILD" = docker ]; then
    if have docker; then ok "docker (BUILD=docker)"; else bad "docker is not installed (BUILD=docker)"; fi
  fi

  echo "== this checkout"
  if [ -n "$TAG" ]; then ok "images will be tagged $TAG"; else bad "no git commit to tag the images with"; fi
  if [ -n "$(git status --porcelain 2>/dev/null)" ]; then
    note "there are uncommitted changes: \`deploy\` and \`rollout\` refuse unless ALLOW_DIRTY=1, because the tag would not describe the images"
  fi
  if grep -q "$PROJECT" "$OVERLAY/kustomization.yaml" && grep -q "@$PROJECT.iam" "$OVERLAY/workload-identity.yaml"; then
    ok "$OVERLAY names the same project as $STACK_FILE"
  else
    bad "$OVERLAY does not name project $PROJECT (images or service accounts): it and $STACK_FILE must agree"
  fi

  echo "== account"
  ask value auth list --filter=status:ACTIVE --format 'value(account)' || true
  if [ -n "$value" ]; then ok "gcloud is logged in"; else bad "gcloud is not logged in: gcloud auth login"; fi

  # The rest of this block is about creating the infrastructure, which the deploy workflow's identity can
  # neither do nor see: `rollout` goes straight to the images and the data.
  if [ "$scope" = infra ]; then
  echo "== project"
  if ask value projects describe "$PROJECT" --format 'value(lifecycleState)' && [ "$value" = ACTIVE ]; then
    ok "project $PROJECT is ACTIVE"
  else
    bad "project $PROJECT is not ACTIVE or cannot be read (state: ${value:-unknown})"
  fi
  if ask value billing projects describe "$PROJECT" --format 'value(billingEnabled)' && [ "$value" = True ]; then
    ok "billing is enabled (credits and budget are not visible to this script: confirm them with the billing account's owner)"
  else
    bad "billing is not enabled for $PROJECT, or cannot be read"
  fi

  echo "== APIs"
  if ask list services list --enabled --project "$PROJECT" --format 'value(config.name)'; then
    missing=""
    for api in artifactregistry compute iam serviceusage storage; do
      printf '%s\n' "$list" | grep -qx "$api.googleapis.com" || missing="$missing $api"
    done
    [ "$BUILD" != cloudbuild ] || printf '%s\n' "$list" | grep -qx "cloudbuild.googleapis.com" || missing="$missing cloudbuild"
    if [ -z "$missing" ]; then ok "the APIs the deployment builds on are enabled"
    else bad "not enabled, and this script does not enable them:$missing"; fi
    for api in container cloudresourcemanager iamcredentials sts; do
      printf '%s\n' "$list" | grep -qx "$api.googleapis.com" || note "$api.googleapis.com is not enabled yet: \`deploy\` enables it (infra/)"
    done
  else
    bad "the enabled APIs of $PROJECT cannot be listed"
  fi
  fi

  echo "== images and data the pods need"
  if gcq artifacts repositories describe "$REPO" --location "$REGION" --project "$PROJECT" >/dev/null; then
    ok "image repository $IMAGES"
  else
    bad "image repository $REPO does not exist in $REGION (scripts/deploy_cloudrun.sh setup creates it)"
  fi
  if ask value storage cat "$DATA_PREFIX/latest.json"; then
    version="$(printf '%s' "$value" | sed -n 's/.*"data_version": *"\([^"]*\)".*/\1/p' | head -n 1)"
    prefix="$(printf '%s' "$value" | sed -n 's/.*"prefix": *"\([^"]*\)".*/\1/p' | head -n 1)"
    prefix="${prefix:-$DATA_PREFIX/$version}"
    if [ -n "$version" ] && gcq storage ls "$prefix/fomo.duckdb" >/dev/null && gcq storage ls "$prefix/docs.jsonl.gz" >/dev/null; then
      ok "data version $version is published: fomo.duckdb and docs.jsonl.gz under $prefix"
    else
      bad "$DATA_PREFIX/latest.json names version '${version:-?}', but its fomo.duckdb or docs.jsonl.gz is missing"
    fi
  else
    bad "$DATA_PREFIX/latest.json cannot be read: agent-api would have no data to download"
  fi
  if ask value storage cat "$INDEX_URI.manifest.json"; then
    chunks="$(printf '%s' "$value" | sed -n 's/.*"chunks": *\([0-9]*\).*/\1/p' | head -n 1)"
    bytes="$(printf '%s' "$value" | sed -n 's/.*"archive_bytes": *\([0-9]*\).*/\1/p' | head -n 1)"
    if ask value storage ls -l "$INDEX_URI" && printf '%s' "$value" | grep -q "^ *$bytes "; then
      ok "vector index $(basename "$INDEX_URI"): $chunks chunks, $bytes bytes, as its manifest says"
    else
      bad "the archive $INDEX_URI is missing or its size is not the manifest's ($bytes bytes)"
    fi
  else
    bad "$INDEX_URI.manifest.json cannot be read: rag-api would have no index to download"
  fi

  if [ "$scope" = infra ]; then
  echo "== capacity"
  if ask value compute regions list --project "$PROJECT" --filter "name=$REGION" --flatten 'quotas[]' \
       --format 'value(quotas.metric,quotas.limit,quotas.usage)'; then
    free="$(printf '%s\n' "$value" | awk '$1 == "CPUS" {printf "%d", $2 - $3}')"
    if [ "${free:-0}" -ge 8 ]; then ok "CPU quota in $REGION: $free free (the cluster needs about 4 to 8)"
    else note "CPU quota in $REGION: ${free:-unknown} free; the cluster needs about 4 to 8"; fi
    # Every node has a public address of its own (it pulls images and reaches the bucket with it) and the
    # load balancer has one. A project that never asked for more has 8 per region, which is the tightest
    # limit this deployment meets: a quota that runs out leaves pods Pending, it does not fail the deploy.
    free="$(printf '%s\n' "$value" | awk '$1 == "IN_USE_ADDRESSES" {printf "%d", $2 - $3}')"
    if [ "${free:-0}" -ge 10 ]; then ok "external addresses in $REGION: $free free (one per node and one for the load balancer: about 5 to 7)"
    else note "external addresses in $REGION: ${free:-unknown} free; one per node and one for the load balancer are needed, about 5 to 7. If pods stay Pending, look for IN_USE_ADDRESSES in the events and ask for more (console: IAM & Admin > Quotas)"; fi
  else
    note "the quotas of $REGION cannot be read"
  fi

  echo "== what exists already"
  found=1                                   # (without the API there is no cluster, and nothing to ask)
  if printf '%s\n' "${list:-}" | grep -qx "container.googleapis.com"; then found=0; cluster_exists || found=$?; fi
  case "$found" in
    0) ok "cluster $CLUSTER exists (status: $(tr -d '\r' < "$OUT")); which model answers on it: scripts/deploy_gke.sh llm" ;;
    1) note "there is no cluster $CLUSTER yet: \`deploy\` creates it (about 10 minutes; it costs money while it exists)" ;;
    *) bad "cannot tell whether the cluster $CLUSTER exists: $(tr -d '\r' < "$ERR" | head -n 1)" ;;
  esac
  found=0; state_bucket_exists || found=$?
  case "$found" in
    0) ok "Pulumi state bucket $STATE_BUCKET" ;;
    1) note "there is no Pulumi state bucket yet: \`deploy\` creates $STATE_BUCKET" ;;
    *) bad "cannot tell whether the Pulumi state bucket $STATE_BUCKET exists: $(tr -d '\r' < "$ERR" | head -n 1)" ;;
  esac
  if [ "$VERTEX_ACCESS" = true ]; then
    note "$STACK_FILE gives agent-api's identity access to Vertex AI (vertexAccess: true)"
  else
    ok "agent-api's identity gets no access to Vertex AI (vertexAccess: false): the cluster cannot call a model"
  fi
  if ask value run services list --project "$PROJECT" --format 'value(metadata.name)' && [ -n "$value" ]; then
    public=""
    for svc in $value; do
      ask members run services get-iam-policy "$svc" --region "$REGION" --project "$PROJECT" --format 'value(bindings.members)' || true
      case "$members" in *allUsers*) public="$public $svc" ;; esac
    done
    [ -z "$public" ] || note "Cloud Run services of Milestone 4 that anyone can still call:$public (docs/deployment.md, \"The old Cloud Run services\")"
  fi
  fi

  echo
  if [ "$PROBLEMS" -eq 0 ]; then
    echo "check: nothing stands in the way. Nothing was created or changed."
  else
    echo "check: $PROBLEMS problem(s) above. Nothing was created or changed."
    return 1
  fi
}

# ---- the steps of a deployment -----------------------------------------------------------------------------
# An image's tag is the commit it was built from, and nothing else ever gets that tag: a tag that exists is
# never built again, so whatever was pushed first under it is what every later rollout of that commit runs.
# Two things would break that, and both are refused. A checkout with changes no commit holds (ALLOW_DIRTY=1
# overrides, for an experiment of one's own); and, in build_images, building for a TAG that is not the commit
# checked out.
clean_or_stop() {
  local dirty
  dirty="$(git status --porcelain 2>/dev/null || true)"
  if [ -n "$dirty" ] && [ -z "${ALLOW_DIRTY:-}" ]; then
    printf '%s\n' "$dirty" | sed -n '1,10p' >&2          # which ones: the first ten, as git names them
    die "there are uncommitted changes (above), so the tag $TAG would not describe the images. Commit them, or set ALLOW_DIRTY=1."
  fi
}
image_exists() { gcq artifacts docker images describe "$IMAGES/$1:$TAG" --project "$PROJECT" > /dev/null; }

# The three images, as k8s/overlays/gke/kustomization.yaml names them. The page has a name of its own here:
# an image that exists for the commit is not built again, and fomo/frontend:<commit> is what
# scripts/deploy_cloudrun.sh pushes, with the Cloud Run API's address built into the page. A page that calls
# that API (a real model, open to anyone) must never be what this cluster serves.
PAGE_IMAGE=frontend-k8s
IMAGE_NAMES="agent rag $PAGE_IMAGE"

build_images() {
  local name
  for name in $IMAGE_NAMES; do
    if image_exists "$name"; then
      log "image $name:$TAG is already in the repository: not built again"
      continue
    fi
    # TAG=<an earlier commit> is how a person goes back to that commit's images. If one of them is not in
    # the repository, building it here would put this checkout's code under that commit's name.
    if [ "$TAG" != "$HEAD_TAG" ] && [ -z "${ALLOW_DIRTY:-}" ]; then
      die "there is no image $name:$TAG, and this checkout is at ${HEAD_TAG:-no commit}, not at $TAG: check that commit out to build it. Nothing was built or rolled out."
    fi
    log "building $IMAGES/$name:$TAG ($BUILD)"
    if [ "$BUILD" = docker ]; then
      if [ "$name" = "$PAGE_IMAGE" ]; then   # /api: the page calls its own address and nginx forwards (k8s/base)
        MSYS_NO_PATHCONV=1 docker build -t "$IMAGES/$name:$TAG" --build-arg VITE_API_URL=/api src/frontend
      else
        docker build -t "$IMAGES/$name:$TAG" "src/$name"
      fi
      docker push "$IMAGES/$name:$TAG"
    elif [ "$name" = "$PAGE_IMAGE" ]; then
      # (Git Bash on Windows would turn /api into a Windows path: the variable keeps this argument as it is)
      MSYS2_ARG_CONV_EXCL="_IMAGE" gcs builds submit src/frontend --config src/frontend/cloudbuild.yaml --project "$PROJECT" \
        --substitutions "_IMAGE=$IMAGES/$name:$TAG,_VITE_API_URL=/api"
    else
      gcs builds submit "src/$name" --tag "$IMAGES/$name:$TAG" --project "$PROJECT"
    fi
  done
}

apply_manifests() {
  kubectl --context "$CONTEXT" apply -f k8s/base/namespace.yaml
  if k get configmap agent-llm >/dev/null 2>&1; then
    log "which model answers: FOMO_LLM=$(llm_mode) (the cluster's setting, left as it is)"
  else
    k create configmap agent-llm --from-literal=FOMO_LLM=fake
    log "which model answers: FOMO_LLM=fake (set for the new cluster; only \`scripts/deploy_gke.sh llm\` changes it)"
  fi
  log "applying $OVERLAY with images $TAG"
  render | kubectl --context "$CONTEXT" apply -f -
}

wait_rollout() {   # every pod ready, or the rollouts that failed are undone and the script stops
  local failed="" d
  # (10 minutes for the smallest of the three: a new Autopilot cluster first has to add a node for it)
  k rollout status deployment/frontend --timeout 10m || failed="$failed frontend"
  k rollout status deployment/rag-api --timeout 20m || failed="$failed rag-api"      # downloads the index
  k rollout status deployment/agent-api --timeout 15m || failed="$failed agent-api"  # downloads the data
  [ -z "$failed" ] && return 0
  echo "the rollout did not finish for:$failed" >&2
  k get pods -o wide >&2 || true
  for d in $failed; do
    k logs "deployment/$d" --all-containers --tail 30 >&2 || true
    # back to the revision that was running; the pods of that revision never stopped (maxUnavailable: 0)
    k rollout undo "deployment/$d" >&2 || echo "($d has no earlier revision to go back to)" >&2
  done
  exit 1
}

verify() {
  local mode expected running script i
  IP=""
  log "waiting for the load balancer's address"
  for i in $(seq 1 60); do IP="$(address)"; [ -n "$IP" ] && break; sleep 10; done
  [ -n "$IP" ] || die "the frontend Service has no address after 10 minutes: scripts/deploy_gke.sh status"
  BASE="http://$IP"
  for i in $(seq 1 30); do call GET /healthz; status_is 200 && break; sleep 10; done   # a new address needs a moment
  check "the public entry answers (GET $BASE/healthz)" both 200 ok
  call GET /
  check "the frontend serves the page" both 200 '<div id="root"'
  script="$(printf '%s' "$BODY" | sed -n 's/.*src="\(\/assets\/[^"]*\.js\)".*/\1/p' | head -n 1)"
  call GET "${script:-/assets/missing.js}"
  check "the page is built to call the API under /api on its own address" both 200 '"/api"'
  mode="$(llm_mode)"
  # A rollout is reported when the pods are ready; the Service sends to a new agent-api pod a moment later,
  # and until then nginx answers 502 (k8s_checks.sh, wait_for). /api/health asks no model anything.
  wait_for 60 entry_answers /api/health || true
  call GET /api/health
  check "agent-api answers through the frontend and has its database" both 200 '"db_exists":true'
  check "agent-api runs what the cluster is set to (FOMO_LLM=$mode)" has "\"llm\":\"$mode\""
  check "agent-api retrieves with keyword search plus rag-api (hybrid)" has '"retriever":"hybrid"'
  call GET /api/docs
  check "the API's other routes have no way in from outside (GET /api/docs -> 404)" status_is 404
  ask expected storage cat "$INDEX_URI.manifest.json" || true
  expected="$(printf '%s' "$expected" | sed -n 's/.*"chunks": *\([0-9]*\).*/\1/p' | head -n 1)"
  running="$(MSYS_NO_PATHCONV=1 k exec deployment/rag-api -c rag-api -- python -c "import json, urllib.request; print(json.load(urllib.request.urlopen('http://127.0.0.1:8001/health', timeout=5))['chunks'])" 2>/dev/null || true)"
  check "rag-api serves the whole index (${running:-?} of ${expected:-?} chunks)" eval '[ -n "$expected" ] && [ "$running" = "$expected" ]'
  # The second hop of a question: agent-api's pod to rag-api, through its Service. A question is answered
  # without it (retrieval falls back to keyword search), so nothing above notices when it is cut: a selector,
  # a port or a network policy that a commit got wrong. Waited for first, like the hop before it.
  wait_for "${FOMO_ROUTE_WAIT:-60}" agent_reaches_rag || true
  check "agent-api reaches rag-api through its Service" agent_reaches_rag
  if [ "$mode" = fake ]; then
    call POST /api/ask '{"question":"Which repositories have the most stars?"}'
    check "one question goes through the whole app and is answered by the fake LLM (no model call)" \
      eval 'status_is 200 && has "\"behavior\":\"answer\"" && has "[fake LLM]"'
    check "its retrieval went through rag-api: chunks in the trace, no retrieval error" \
      eval 'has "\"retrieved_ids\":[\"" && has "\"retrieval_error\":null"'
  else
    echo "NOTE  FOMO_LLM=$mode: a real model answers, so this script asked nothing. The one live check is a"
    echo "      single question in the browser, by the team's model owner."
  fi
  echo
  echo "app: $BASE     status: $BASE/api/health"
  summary "deployment"
}

usage() { sed -n '2,31p' scripts/deploy_gke.sh; }

# ---- commands ----------------------------------------------------------------------------------------------
cmd="${1:-}"; cmd="${cmd#--}"                  # --check, --plan and --deploy work too
case "$cmd" in
  check)
    require_project
    check_all infra
    ;;

  plan)
    require_project
    check_all infra || die "plan: fix the problems above first"
    echo
    echo "== infrastructure: what \`pulumi up\` would change (a preview changes nothing)"
    found=0; state_bucket_exists || found=$?
    [ "$found" -le 1 ] || cannot_tell "the Pulumi state bucket $STATE_BUCKET"
    if [ "$found" -eq 0 ]; then      # the bucket is there: is the stack in it?
      pu stack select "$STACK" --non-interactive > /dev/null 2> "$ERR" || found=1
      if [ "$found" -eq 1 ] && ! grep -q "no stack named" "$ERR"; then
        # a login that ran out, a broken uv environment ...: not "nothing deployed yet"
        cat "$ERR" >&2
        die "plan: the Pulumi stack $STACK in $STATE_BUCKET cannot be opened (the error above)"
      fi
    fi
    if [ "$found" -eq 0 ]; then
      pu preview --stack "$STACK" --non-interactive --diff     # (Pulumi holds its lock in the state bucket meanwhile)
    else
      # No state yet, so this is a first deployment: preview it against a throw-away state on this machine.
      scratch="$(mktemp -d)"
      note "no Pulumi state yet in $STATE_BUCKET: previewing a first deployment, where everything in infra/ is new"
      SCRATCH_STATE="file://$(cygpath -m "$scratch" 2>/dev/null || echo "$scratch")"
      pu stack select "$STACK" --create --non-interactive
      pu preview --stack "$STACK" --non-interactive
      SCRATCH_STATE=""
      rm -rf "$scratch"
    fi
    echo
    echo "== images (tag $TAG)"
    for name in $IMAGE_NAMES; do
      if image_exists "$name"; then echo "   $IMAGES/$name:$TAG exists: not built again"
      else echo "   $IMAGES/$name:$TAG would be built ($BUILD)"; fi
    done
    echo
    echo "== Kubernetes objects of $OVERLAY"
    render | awk '/^kind:/ {kind=$2} /^  name:/ && kind {print "   " kind "/" $2; kind=""}'
    echo "   plus the ConfigMap agent-llm, created with FOMO_LLM=fake when the cluster has none"
    echo
    echo "plan: nothing was created or changed. To do it: scripts/deploy_gke.sh deploy"
    ;;

  deploy)
    require_project
    clean_or_stop
    check_all infra || die "deploy: fix the problems above first. Nothing was created or changed."
    cat <<EOF

About to deploy to project $PROJECT ($REGION): the Autopilot cluster $CLUSTER and its identities (infra/),
three images tagged $TAG, and the manifests of $OVERLAY.
The cluster and its load balancer cost money for as long as they exist (docs/deployment.md has the estimate);
\`scripts/deploy_gke.sh destroy\` removes them. A new cluster answers with the offline fake LLM.
EOF
    confirm "$PROJECT" "Deploy?"

    log "infrastructure (pulumi up)"
    found=0; state_bucket_exists || found=$?
    [ "$found" -le 1 ] || cannot_tell "the Pulumi state bucket $STATE_BUCKET"
    if [ "$found" -eq 1 ]; then
      log "creating the Pulumi state bucket $STATE_BUCKET (private, versioned)"
      gc storage buckets create "$STATE_BUCKET" --project "$PROJECT" --location "$REGION" \
        --uniform-bucket-level-access --public-access-prevention
      gc storage buckets update "$STATE_BUCKET" --versioning
    fi
    pu stack select "$STACK" --create --non-interactive
    pu up --stack "$STACK" --non-interactive --yes

    credentials
    build_images
    apply_manifests
    wait_rollout
    verify
    ;;

  rollout)
    require_project
    clean_or_stop
    check_all rollout || die "rollout: fix the problems above first. Nothing was changed."
    found=0; cluster_exists || found=$?
    [ "$found" -ne 1 ] || die "there is no cluster $CLUSTER: scripts/deploy_gke.sh deploy creates it"
    [ "$found" -eq 0 ] || cannot_tell "the cluster $CLUSTER"
    credentials
    build_images
    apply_manifests
    wait_rollout
    verify
    ;;

  verify)
    require_project; credentials
    verify
    ;;

  llm)
    require_project; credentials
    case "${2:-}" in
      "")
        echo "FOMO_LLM=$(llm_mode)   (ConfigMap agent-llm in namespace $NS of cluster $CLUSTER)"
        ask value projects get-iam-policy "$PROJECT" --flatten 'bindings[].members' \
          --filter "bindings.role=roles/aiplatform.user AND bindings.members=serviceAccount:$AGENT_SA" --format 'value(bindings.role)' || true
        echo "agent-api's identity $([ -n "$value" ] && echo "MAY" || echo "may not") call Vertex AI (vertexAccess in $STACK_FILE)"
        ;;
      fake)
        k create configmap agent-llm --from-literal=FOMO_LLM=fake --dry-run=client -o yaml | kubectl --context "$CONTEXT" apply -f -
        # Stop first, start second. A rolling restart keeps the old pod answering until its replacement is
        # ready (maxUnavailable: 0): minutes while the data downloads, and for good if the new pod never
        # starts. This command exists to end model calls, so the pod that can make them goes now, and the
        # page answers questions with an error until the new pod is up.
        k scale deployment/agent-api --replicas 0
        k delete pods -l app=agent-api --grace-period 1 --wait=true --timeout 120s ||
          die "agent-api's pod could not be stopped (above). The Deployment is at 0 replicas; look at: scripts/deploy_gke.sh status"
        left="$(k get pods -l app=agent-api -o name)"
        [ -z "$left" ] || die "agent-api still has a pod ($left). The Deployment is at 0 replicas; look at: scripts/deploy_gke.sh status"
        log "agent-api is stopped: nothing on this cluster can call a model now"
        k scale deployment/agent-api --replicas 1
        k rollout status deployment/agent-api --timeout 15m
        log "agent-api answers with the offline fake LLM: no model is called"
        ;;
      vertex)
        ask value projects get-iam-policy "$PROJECT" --flatten 'bindings[].members' \
          --filter "bindings.role=roles/aiplatform.user AND bindings.members=serviceAccount:$AGENT_SA" --format 'value(bindings.role)' || true
        if [ -z "$value" ]; then
          echo "agent-api's identity ($AGENT_SA) has no access to Vertex AI, so the real model stays off." >&2
          echo "To give it access: set fomosavior-gke:vertexAccess to \"true\" in $STACK_FILE (a reviewed commit)," >&2
          echo "run scripts/deploy_gke.sh deploy, then this command again. Nothing was changed." >&2
          exit 1
        fi
        cat <<EOF
This makes every question on the public page call Gemini on Vertex AI: 2 to 4 model calls a question.
Limits in force in the running pod (k8s/base/agent-api.env): $(k exec deployment/agent-api -c agent-api -- printenv FOMO_RATE_PER_CLIENT FOMO_RATE_GLOBAL FOMO_DAILY_CAP 2>/dev/null | tr '\n' ' ' | awk '{print $1 " questions a minute per client, " $2 " a minute and " $3 " a day in total"}')

Before this is switched on, all three (docs/deployment.md, "Which model answers"):
  1. Google's answer on the project is known, and the team has agreed to go on.
  2. agent-api stops calling the model by itself after a policy refusal (403) or any other 403
     (src/agent/agent/api.py): the first one stops every later model call of the pod, and /api/health
     shows model_stopped. The stop lives in the process, so a restart of the pod allows one more try;
     \`llm fake\` ends calls for good.
  3. You are the team's model owner, and you will ask the one live question yourself, by hand.
Off again at once: scripts/deploy_gke.sh llm fake
EOF
        confirm real-model "Switch the public app to the real model?"
        k create configmap agent-llm --from-literal=FOMO_LLM=vertex --dry-run=client -o yaml | kubectl --context "$CONTEXT" apply -f -
        k rollout restart deployment/agent-api
        k rollout status deployment/agent-api --timeout 15m
        need_address
        call GET /api/health
        echo "$BODY"
        log "agent-api now calls the real model. This script asked no question: check with one, by hand."
        ;;
      *) die "usage: scripts/deploy_gke.sh llm [fake|vertex]" ;;
    esac
    ;;

  status)
    require_project; credentials
    k get deployments,pods,services,networkpolicies -o wide
    echo
    echo "FOMO_LLM=$(llm_mode)"
    IP="$(address)"
    if [ -n "$IP" ]; then echo "app: http://$IP"; else echo "app: no address yet"; fi
    ;;

  url)
    require_project; credentials; need_address
    echo "$BASE"
    ;;

  scale)
    [[ "${2:-}" =~ ^[0-9]+$ ]] || die "usage: scripts/deploy_gke.sh scale <frontend replicas>"
    require_project; credentials
    log "before"; k get pods -l app=frontend
    k scale deployment/frontend --replicas "$2"
    k rollout status deployment/frontend --timeout 10m
    log "after"; k get pods -l app=frontend -o wide
    ;;

  scale-demo)
    require_project; credentials; need_address
    start="$(k get deployment frontend -o 'jsonpath={.spec.replicas}')"; more=$((start + 2))
    hold="${FOMO_SCALE_HOLD:-20}"            # seconds to stay at each size, so the screen can be read
    echo "== $(stamp) before: the frontend Deployment and its pods"
    k get deployment frontend
    k get pods -l app=frontend -o wide
    echo "== $(stamp) load: GET $BASE/healthz, one request after another (answered by nginx: no API call, no model call)"
    load_start /healthz
    sleep "$((hold / 4))"
    echo "== $(stamp) scale up: kubectl scale deployment/frontend --replicas $more"
    k scale deployment/frontend --replicas "$more"
    k rollout status deployment/frontend --timeout 10m
    k get pods -l app=frontend -o wide
    echo "ready replicas: $(k get deployment frontend -o 'jsonpath={.status.readyReplicas}')"
    sleep "$hold"
    echo "== $(stamp) scale down: kubectl scale deployment/frontend --replicas $start"
    k scale deployment/frontend --replicas "$start"
    k rollout status deployment/frontend --timeout 10m
    # The pods that leave serve on for a while (k8s/overlays/gke/frontend-drain.yaml). The requests keep
    # running until those pods are gone, so that the moment they stop listening is part of what is counted.
    for _ in $(seq 1 40); do
      [ "$(k get pods -l app=frontend -o name | wc -l)" -le "$start" ] && break
      sleep 3
    done
    sleep "$hold"
    echo "== $(stamp) after: back to $start"
    k get deployment frontend
    k get pods -l app=frontend -o wide
    echo "== replies of GET /healthz during the demonstration, by status"
    load_stop
    check "every one of the $LOAD_TOTAL requests was answered with 200" all_answered
    check "the Deployment is back at $start ready replicas" [ "$(k get deployment frontend -o 'jsonpath={.status.readyReplicas}')" = "$start" ]
    summary "scaling demonstration"
    ;;

  restart)
    require_project; credentials
    k rollout restart deployment/rag-api deployment/agent-api
    k rollout status deployment/rag-api --timeout 20m
    k rollout status deployment/agent-api --timeout 15m
    ;;

  render)
    render
    ;;

  destroy)
    require_project
    found=0; state_bucket_exists || found=$?
    [ "$found" -le 1 ] || cannot_tell "the Pulumi state bucket $STATE_BUCKET"
    if [ "$found" -eq 1 ]; then
      echo "There is no Pulumi state ($STATE_BUCKET): this script has deployed nothing here, so there is nothing to delete."
      exit 0
    fi
    cat <<EOF
About to delete, in project $PROJECT (Pulumi stack $STACK, state in $STATE_BUCKET):
  - the namespace $NS of cluster $CLUSTER: the app's pods and its load balancer (the public address);
  - what infra/ created: the cluster $CLUSTER, the service accounts fomo-gke-nodes, fomo-gke-agent,
    fomo-gke-rag and fomo-gke-deployer, their role bindings, and the GitHub identity pool.
Not touched: the bucket and its data, the images, the Cloud Run services, the training resources, the
state bucket, and the APIs that were enabled.
EOF
    confirm "destroy-$CLUSTER" "Delete all of that?"
    for tool in pulumi uv; do have "$tool" || die "$tool is not installed"; done
    found=0; cluster_exists || found=$?
    case "$found" in
      0) credentials
         # first the namespace: its Service owns the load balancer, which must go before the cluster does
         kubectl --context "$CONTEXT" delete namespace "$NS" --ignore-not-found --timeout 10m ;;
      1) log "there is no cluster $CLUSTER: nothing to delete inside it" ;;
      # not "no cluster": deleting the cluster without its namespace first would leave the load balancer,
      # and its hourly charge, behind
      *) cannot_tell "the cluster $CLUSTER" ;;
    esac
    pu stack select "$STACK" --non-interactive
    pu destroy --stack "$STACK" --non-interactive --yes
    # The one thing that would go on costing money if a step above went wrong: the load balancer's rule and
    # its address. Looked for, never deleted here.
    left=""
    ask left compute forwarding-rules list --project "$PROJECT" --filter "description~'$NS/frontend'" \
      --format 'value(name,region.basename())' || echo "note  the load balancer rules of the project could not be listed: look at the console (Network services > Load balancing)"
    if [ -n "$left" ]; then
      cat >&2 <<EOF

WARNING: the cluster is gone, but a load balancer rule of the app is still there and still costs money:
$left
Delete it (and check Network services > Load balancing in the console):
  gcloud compute forwarding-rules delete <name> --region <region> --project $PROJECT
EOF
      exit 1
    fi
    cat <<EOF

Deleted. Left in place, to remove by hand when the course is over:
  images          gcloud artifacts docker images list $IMAGES
  Pulumi state    $STATE_BUCKET
  kubectl entry   kubectl config delete-context $CONTEXT
EOF
    ;;

  *)
    usage; exit 1 ;;
esac
