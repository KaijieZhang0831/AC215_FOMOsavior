#!/usr/bin/env bash
# The app on a Kubernetes cluster on this machine (kind): the manifests of k8s/ with synthetic data and the
# offline fake LLM. No Google login, no model call, no cloud resource. Run from anywhere in the repo.
#
#   scripts/k8s_local.sh up           create the cluster fomo-local (once), build the three images, load them,
#                                     apply k8s/overlays/local, wait for every pod and until the app answers
#                                     through its Services; then http://127.0.0.1:8080
#   scripts/k8s_local.sh test         check the deployment through its public entry and from inside the cluster
#   scripts/k8s_local.sh limits       ask until the request limit of POST /ask refuses (429), check the refusal
#   scripts/k8s_local.sh scale N      run the frontend with N replicas and list its pods
#   scripts/k8s_local.sh scale-demo   the scaling demonstration: 1 -> 3 -> 1 frontend replicas while requests
#                                     to GET /healthz keep running; prints every step and the replies by status
#   scripts/k8s_local.sh failures     what happens when things break: a pod is deleted, agent-api is replaced
#                                     under load, an image does not exist (the rollout stops and is undone),
#                                     the retrieval service is gone
#   scripts/k8s_local.sh retriever fake|http
#                                     fake: the sample chunks packaged with the agent, which the browser tests
#                                     (src/frontend/e2e) expect; http: back to rag-api, the overlay's setting
#   scripts/k8s_local.sh status       deployments, pods, services, network policies
#   scripts/k8s_local.sh logs         the last lines of every pod's log
#   scripts/k8s_local.sh down         delete the cluster (and with it everything above)
#
# Every kubectl call names the context kind-fomo-local, so this script cannot touch another cluster, whatever
# the current context is. Needs Docker, kind and kubectl. SKIP_BUILD=1 reuses the images of the last `up`.
# Browser tests against this cluster: scripts/k8s_local.sh retriever fake, then in src/frontend:
#   E2E_BASE_URL=http://127.0.0.1:8080 E2E_API_URL=http://127.0.0.1:8080/api npx playwright test
set -euo pipefail
cd "$(dirname "$0")/.."
# Git Bash on Windows rewrites arguments that look like paths: /app/... inside a container, and also the
# build argument VITE_API_URL=/api, which would bake "C:/Program Files/Git/api" into the page.
export MSYS_NO_PATHCONV=1

CLUSTER="${FOMO_KIND_CLUSTER:-fomo-local}"
CONTEXT="kind-$CLUSTER"
NS=fomo
OVERLAY=k8s/overlays/local
BASE="http://127.0.0.1:8080"               # kind-cluster.yaml publishes the frontend's NodePort here
IMAGES="fomo-local/agent:dev fomo-local/rag:dev fomo-local/frontend:dev"
. scripts/k8s_checks.sh                   # call, check, has, status_is, both, wait_for, entry_answers, load_start, ...
k() { kubectl --context "$CONTEXT" --namespace "$NS" "$@"; }
log() { echo "== $*"; }
need() { command -v "$1" >/dev/null 2>&1 || { echo "$1 is not installed: $2"; exit 1; }; }

need_cluster() {
  need kubectl "https://kubernetes.io/docs/tasks/tools/"
  need curl "it is part of Git for Windows, macOS and every Linux distribution"
  kubectl config get-contexts -o name 2>/dev/null | grep -qx "$CONTEXT" ||
    { echo "no cluster $CLUSTER on this machine: run scripts/k8s_local.sh up"; exit 1; }
}

field() { k get "$1" -o "jsonpath=$2"; }
not_ready() {   # the Deployments that do not have every replica ready (nothing when all have)
  k get deployments -o 'jsonpath={range .items[*]}{.metadata.name} {.status.readyReplicas} {.spec.replicas}{"\n"}{end}' |
    while read -r name ready wanted; do
      [ "${ready:-0}" = "${wanted:-x}" ] || echo "$name"
    done
}

# Ready pods are not yet an app that answers (k8s_checks.sh, wait_for). So after a rollout, wait for the two
# hops of a question, each through its Service as the app itself uses it: this machine -> frontend -> agent-api
# (entry_answers /api/health), and agent-api's pod -> rag-api.
agent_reaches_rag() {
  k exec deploy/agent-api -c agent-api -- python -c \
    "import urllib.request; urllib.request.urlopen('http://rag-api:8001/health', timeout=3)"
}
wait_routes() {   # or say which hop does not answer
  wait_for 90 entry_answers /api/health ||
    { echo "the pods are ready, but $BASE/api/health (frontend -> agent-api) does not answer after 90 s"; return 1; }
  wait_for 90 agent_reaches_rag ||
    { echo "the pods are ready, but agent-api does not reach rag-api through its Service after 90 s"; return 1; }
}

wait_ready() {   # (generous: a CI runner has two CPUs, and rag-api embeds the sample documents before it serves)
  k rollout status deployment/frontend --timeout 180s
  k rollout status deployment/rag-api --timeout 600s
  k rollout status deployment/agent-api --timeout 600s
  wait_routes
}

case "${1:-}" in
  up)
    need docker "install Docker Desktop (or Docker Engine)"
    need kind "https://kind.sigs.k8s.io/docs/user/quick-start/#installation"
    need kubectl "https://kubernetes.io/docs/tasks/tools/"
    docker info >/dev/null 2>&1 || { echo "Docker is not running: start it and run this again."; exit 1; }
    if ! kind get clusters 2>/dev/null | grep -qx "$CLUSTER"; then
      log "creating the kind cluster $CLUSTER (the page will be on $BASE)"
      kind create cluster --name "$CLUSTER" --config "$OVERLAY/kind-cluster.yaml" --wait 120s
    fi
    if [ -z "${SKIP_BUILD:-}" ]; then
      log "building the images from this checkout"
      docker build -q -t fomo-local/agent:dev src/agent
      docker build -q -t fomo-local/rag:dev src/rag
      # /api: the page calls the address it was loaded from, and nginx forwards to agent-api (k8s/base)
      docker build -q -t fomo-local/frontend:dev --build-arg VITE_API_URL=/api src/frontend
    fi
    log "loading the images into the cluster"
    # shellcheck disable=SC2086
    kind load docker-image $IMAGES --name "$CLUSTER"
    existed=0; k get deployment agent-api >/dev/null 2>&1 && existed=1
    kubectl --context "$CONTEXT" apply -f k8s/base/namespace.yaml
    # two files Kustomize cannot read from outside its folder: the schema `agent fake-db` builds the
    # synthetic database from, and the sample documents rag-api indexes
    k create configmap local-fixtures \
      --from-file=metrics_schema.sql=src/corpus/corpus/metrics_schema.sql \
      --from-file=docs.sample.jsonl=src/rag/tests/fixtures/docs.sample.jsonl \
      --dry-run=client -o yaml | kubectl --context "$CONTEXT" apply -f -
    log "applying $OVERLAY"
    kubectl --context "$CONTEXT" apply -k "$OVERLAY"
    if [ "$existed" = 1 ]; then
      # `apply` keeps what `retriever fake` set by hand, so take that back: `up` leaves the overlay's state.
      k set env deployment/agent-api FOMO_RETRIEVER- >/dev/null
      # the tag `dev` does not change when an image is rebuilt, so pods that already run are replaced
      k rollout restart deployment/agent-api deployment/rag-api deployment/frontend
    fi
    wait_ready
    k get pods
    cat <<EOF

running on the cluster $CLUSTER: synthetic data and the offline fake LLM, no credentials.
  web app : $BASE
  status  : $BASE/api/health    (agent-api, through the frontend's nginx)
  try     : What changed in recent ollama releases?              (answer, with chunks from rag-api)
            What's the most popular Python package manager?      (clarifying question)
            Which companies use uv in production?                (refusal)
  checks  : scripts/k8s_local.sh test
  stop    : scripts/k8s_local.sh down
EOF
    ;;

  test)
    need_cluster
    log "the public entry ($BASE)"
    call GET /
    check "the frontend serves the page" both 200 '<div id="root"'
    script="$(printf '%s' "$BODY" | sed -n 's/.*src="\(\/assets\/[^"]*\.js\)".*/\1/p' | head -n 1)"
    call GET "${script:-/assets/missing.js}"
    check "the page is built to call the API under /api on its own address" both 200 '"/api"'
    call GET /healthz
    check "GET /healthz is answered by nginx" both 200 ok
    call GET /api/health
    check "GET /api/health reaches agent-api: fake LLM, database present" \
      eval 'status_is 200 && has "\"llm\":\"fake\"" && has "\"db_exists\":true"'
    retriever="$(printf '%s' "$BODY" | sed -n 's/.*"retriever":"\([^"]*\)".*/\1/p')"

    log "one question of each kind (POST /api/ask)"
    call POST /api/ask '{"question":"What changed in recent ollama releases?"}'
    check "a question is answered by the fake LLM from the synthetic database" \
      eval 'status_is 200 && has "\"behavior\":\"answer\"" && has "[fake LLM]"'
    check "the answer states the data window of the synthetic database" has '"end":"2026-10-14"'
    session="$(printf '%s' "$BODY" | sed -n 's/.*"session_id":"\([^"]*\)".*/\1/p')"
    if [ "$retriever" = "http" ]; then
      check "its trace lists chunks retrieved from rag-api, without a retrieval error" \
        eval 'has "\"retrieved_ids\":[\"" && has "\"retrieval_error\":null"'
    else
      echo "SKIP  chunks from rag-api (agent-api runs with FOMO_RETRIEVER=$retriever: scripts/k8s_local.sh retriever http)"
    fi
    call POST /api/ask '{"question":"What'"'"'s the most popular Python package manager?"}'
    check "a vague question gets a clarifying question" both 200 '"behavior":"clarify"'
    call POST /api/ask '{"question":"Which companies use uv in production?"}'
    check "a question the data cannot answer is refused" both 200 '"behavior":"refuse"'
    call POST /api/ask '{"question":""}'
    check "an empty question is rejected by the API's own validation" status_is 422
    call DELETE "/api/sessions/$session"
    check "DELETE /api/sessions/<id> forgets the conversation" both 200 '"cleared":true'

    log "what is not reachable from outside"
    call GET /api/docs
    check "the API's interactive docs have no route (GET /api/docs -> 404)" status_is 404
    call GET /api/openapi.json
    check "GET /api/openapi.json -> 404" status_is 404
    call GET /api/retrieve
    check "the retrieval service has no route (GET /api/retrieve -> 404)" status_is 404
    call POST /ask '{"question":"x"}'
    check "POST /ask without the /api prefix does not reach the API" refused has '"behavior"'
    call GET /api/ask
    check "GET /api/ask is refused by nginx (only POST is forwarded)" status_is 403
    call POST /api/health '{}'
    check "POST /api/health is refused by nginx (only GET is forwarded)" status_is 403
    big="$(head -c 20000 /dev/zero | tr '\0' a)"
    call POST /api/ask '{"question":"'"$big"'"}'
    check "a 20 kB body is refused by nginx before it reaches the API (413)" status_is 413
    check "agent-api is a ClusterIP service" [ "$(field service/agent-api '{.spec.type}')" = ClusterIP ]
    check "rag-api is a ClusterIP service" [ "$(field service/rag-api '{.spec.type}')" = ClusterIP ]

    log "inside the cluster"
    check "agent-api reaches rag-api, whose index holds chunks" \
      k exec deploy/agent-api -c agent-api -- python -c "import json, sys, urllib.request; h = json.load(urllib.request.urlopen('http://rag-api:8001/health', timeout=5)); sys.exit(0 if h['status'] == 'ok' and h['chunks'] > 0 else 1)"
    check "the frontend reaches agent-api" \
      k exec deploy/frontend -c frontend -- wget -q -T 5 -O /dev/null http://agent-api:8000/health
    check "network policy: the frontend cannot reach rag-api" \
      refused k exec deploy/frontend -c frontend -- wget -q -T 4 -O /dev/null http://rag-api:8001/health
    check "network policy: rag-api cannot reach agent-api" \
      refused k exec deploy/rag-api -c rag-api -- python -c "import urllib.request; urllib.request.urlopen('http://agent-api:8000/health', timeout=4)"
    check "agent-api runs with FOMO_LLM=fake" \
      [ "$(k exec deploy/agent-api -c agent-api -- printenv FOMO_LLM)" = fake ]
    check "agent-api holds no Google credentials and no API key" \
      refused k exec deploy/agent-api -c agent-api -- sh -c 'env | grep -E "^(GOOGLE_APPLICATION_CREDENTIALS|GEMINI_API_KEY|OPENAI_API_KEY)=."'
    check "no pod mounts a Kubernetes API token" \
      refused k exec deploy/agent-api -c agent-api -- test -e /var/run/secrets/kubernetes.io/serviceaccount/token
    check "every Deployment has all its replicas ready" [ -z "$(not_ready)" ]
    echo "      restarts per pod: $(k get pods -o 'jsonpath={range .items[*]}{.metadata.name}={.status.containerStatuses[0].restartCount} {end}')"
    summary "local Kubernetes"
    ;;

  limits)
    need_cluster
    limit="$(k exec deploy/agent-api -c agent-api -- printenv FOMO_RATE_PER_CLIENT)"
    log "asking until POST /api/ask refuses (per client: $limit a minute; the fake LLM answers, nothing is called)"
    accepted=0
    for _ in $(seq 1 $((limit + 5))); do
      call POST /api/ask '{"question":"Which companies use uv in production?"}'
      [ "$STATUS" = 429 ] && break
      accepted=$((accepted + 1))
    done
    echo "   accepted before the refusal: $accepted"
    check "the request over the limit gets 429" status_is 429
    check "at most $limit questions were accepted within the minute" [ "$accepted" -le "$limit" ]
    check "the refusal names the limit and how long to wait" \
      eval 'has "\"error\":\"rate_limited\"" && has "\"limit\":\"client\"" && has "\"retry_after_s\":"'
    check "the refusal carries a Retry-After header" header_has '^retry-after: [0-9]'
    call POST /api/ask '{"question":"Which companies use uv in production?"}' -H 'X-Forwarded-For: 203.0.113.9'
    check "a made-up X-Forwarded-For does not get around the limit" status_is 429
    call GET /api/health
    check "GET /api/health is not limited" status_is 200
    echo "   the limit frees up again within a minute"
    summary "request limits"
    ;;

  scale)
    [[ "${2:-}" =~ ^[0-9]+$ ]] || { echo "usage: scripts/k8s_local.sh scale <replicas>"; exit 1; }
    need_cluster
    log "before"; k get pods -l app=frontend
    k scale deployment/frontend --replicas "$2"
    k rollout status deployment/frontend --timeout 180s
    log "after"; k get pods -l app=frontend -o wide
    ;;

  scale-demo)
    need_cluster
    log "$(stamp) before: the frontend Deployment and its pods"
    k get deployment frontend
    k get pods -l app=frontend -o wide
    log "$(stamp) load: GET $BASE/healthz, one request after another until the demonstration ends (no API call, no model call)"
    load_start /healthz
    sleep 3
    log "$(stamp) scale up: kubectl scale deployment/frontend --replicas 3"
    k scale deployment/frontend --replicas 3
    k rollout status deployment/frontend --timeout 180s
    k get pods -l app=frontend -o wide
    echo "ready replicas: $(field deployment/frontend '{.status.readyReplicas}')   endpoints of the Service: $(k get endpointslices -l kubernetes.io/service-name=frontend -o 'jsonpath={range .items[*].endpoints[?(@.conditions.ready==true)]}{.addresses[0]}{" "}{end}')"
    sleep 5
    log "$(stamp) scale down: kubectl scale deployment/frontend --replicas 1"
    k scale deployment/frontend --replicas 1
    k rollout status deployment/frontend --timeout 180s
    sleep 10                                 # the two pods that leave finish their open requests first
    log "$(stamp) after: back to one replica"
    k get deployment frontend
    k get pods -l app=frontend -o wide
    log "replies of GET /healthz during the demonstration, by status"
    load_stop
    check "every one of the $LOAD_TOTAL requests was answered with 200" all_answered
    check "the Deployment is back at one ready replica" [ "$(field deployment/frontend '{.status.readyReplicas}')" = 1 ]
    summary "scaling demonstration"
    ;;

  failures)
    need_cluster
    log "a frontend pod is deleted: the Deployment replaces it"
    old="$(k get pods -l app=frontend -o 'jsonpath={.items[0].metadata.name}')"
    k delete pod "$old" --wait=true
    k rollout status deployment/frontend --timeout 180s
    new="$(k get pods -l app=frontend -o 'jsonpath={.items[0].metadata.name}')"
    check "a new frontend pod took over ($old -> $new)" eval '[ -n "$new" ] && [ "$new" != "$old" ]'
    wait_for 60 entry_answers / || true      # the Service sends to the new pod a moment after it is ready
    call GET /
    check "the page is served again" status_is 200

    log "agent-api is replaced (rollout restart) while GET /api/health keeps being asked"
    load_start /api/health
    k rollout restart deployment/agent-api
    k rollout status deployment/agent-api --timeout 300s
    sleep 8                                  # the old pod is still leaving
    load_stop
    check "none of the $LOAD_TOTAL requests failed: the new pod was ready before the old one stopped" all_answered
    call GET /api/health
    check "the new agent-api pod has rebuilt its database" both 200 '"db_exists":true'

    log "a rollout to an image that does not exist: the running pod keeps answering, and the rollout is undone"
    k set image deployment/agent-api agent-api=fomo-local/agent:does-not-exist
    check "the rollout does not finish" refused k rollout status deployment/agent-api --timeout 25s
    call GET /api/health
    check "the old agent-api pod still answers during the failed rollout" both 200 '"db_exists":true'
    k rollout undo deployment/agent-api
    k rollout status deployment/agent-api --timeout 300s
    check "after the undo the Deployment runs the image it had" \
      [ "$(field deployment/agent-api '{.spec.template.spec.containers[0].image}')" = fomo-local/agent:dev ]

    log "the retrieval service is gone: questions are still answered, without retrieved context"
    k scale deployment/rag-api --replicas 0
    k rollout status deployment/rag-api --timeout 60s
    k wait --for=delete pod -l app=rag-api --timeout 60s >/dev/null 2>&1 || true
    call POST /api/ask '{"question":"What changed in recent ollama releases?"}'
    check "POST /api/ask still answers" both 200 '"behavior":"answer"'
    check "its trace records the retrieval error" refused has '"retrieval_error":null'
    k scale deployment/rag-api --replicas 1
    k rollout status deployment/rag-api --timeout 600s
    wait_for 60 agent_reaches_rag || true    # the Service sends to the new pod a moment after it is ready
    call POST /api/ask '{"question":"What changed in recent ollama releases?"}'
    check "with rag-api back, retrieval works again within a minute" has '"retrieval_error":null'
    summary "failure handling"
    ;;

  retriever)
    case "${2:-}" in
      fake) need_cluster; k set env deployment/agent-api FOMO_RETRIEVER=fake ;;
      http) need_cluster; k set env deployment/agent-api FOMO_RETRIEVER- ;;   # back to the ConfigMap's value
      *) echo "usage: scripts/k8s_local.sh retriever fake|http"; exit 1 ;;
    esac
    k rollout status deployment/agent-api --timeout 300s
    sleep 6                                  # the old pod is still leaving
    # and the new pod is reached through the Services a moment after it is ready (see wait_for)
    wait_for 60 entry_answers /api/health || echo "note: $BASE/api/health does not answer yet"
    if [ "$2" = http ]; then wait_for 60 agent_reaches_rag || echo "note: agent-api does not reach rag-api yet"; fi
    curl -s -m 10 "$BASE/api/health"; echo
    ;;

  status)
    need_cluster
    k get deployments,pods,services,networkpolicies -o wide
    ;;

  logs)
    need_cluster
    for app in frontend agent-api rag-api; do
      log "$app"; k logs -l "app=$app" --all-containers --tail "${TAIL:-40}" --prefix || true
    done
    ;;

  down)
    need kind "https://kind.sigs.k8s.io/docs/user/quick-start/#installation"
    kind delete cluster --name "$CLUSTER"
    echo "cluster $CLUSTER deleted. The images stay for a fast next start; to remove them: docker rmi $IMAGES"
    ;;

  *)
    sed -n '2,26p' scripts/k8s_local.sh; exit 1 ;;
esac
