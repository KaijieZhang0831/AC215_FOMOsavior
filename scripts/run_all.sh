#!/usr/bin/env bash
# One command, the whole pipeline, each step in its own container:
#   corpus: select -> ingest -> process -> publish -> verify   (hot projects per area, their texts, metrics, data version;
#                                                               publish also exports data/fomo.duckdb, the metrics views the agent queries)
#   rag index                                                  (docs.jsonl -> Chroma vector store in data/vector_db)
#   agent-api + frontend                                       (http://localhost:3000, API on :8000)
#
#   ./scripts/run_all.sh              full run on config/areas.yaml (63 areas; the first corpus pass takes ~1-2 h)
#   SAMPLE=1 ./scripts/run_all.sh     same pipeline on the 2-area sample (config/areas.sample.yaml, ~2 min, ~70 GitHub points);
#                                     everything it writes, and the database the agent then reads, is under data/sample/
#   ./scripts/run_all.sh --serve      skip the data steps, just (re)start agent-api + frontend on what is in data/
#                                     (SAMPLE=1 ./scripts/run_all.sh --serve: on what is in data/sample/)
#   ./scripts/run_all.sh --demo       no GitHub token, no Google credentials: agent-api + frontend on synthetic data with
#                                     the offline fake LLM (docker-compose.demo.yml, the stack CI's end-to-end tests
#                                     use); prints the URLs once both answer
#   ./scripts/run_all.sh --demo-down  stop the demo and remove its containers (its synthetic database goes with them)
#
# Needs Docker with Compose v2 and GITHUB_TOKEN in .env (or secrets/github_token). Without Google credentials
# (GCP_PROJECT + ADC, or GEMINI_API_KEY) the agent runs with the offline fake LLM so the stack still comes up.
# The stack counts as running only once agent-api answers and the metrics database it reads exists (GET /health);
# a missing database stops the script with a message. FOMO_START_TIMEOUT (seconds, default 180) bounds the wait.
# --demo needs only Docker (a current Compose v2: it uses up --wait --wait-timeout) and curl.
set -euo pipefail
cd "$(dirname "$0")/.."
export MSYS_NO_PATHCONV=1                  # Git Bash on Windows: keep /app/... container paths as they are

# ---- demo mode (README "Demo mode") ----------------------------------------------------------------------------
# docker-compose.demo.yml on its own: the stack CI starts for the end-to-end tests. -p repeats the file's `name:` so
# that a COMPOSE_PROJECT_NAME in .env cannot point the demo at the normal stack's containers.
demo_compose() { docker compose -p fomo-demo -f docker-compose.demo.yml "$@"; }

demo_up() {
  command -v docker >/dev/null 2>&1 || { echo "Docker is not installed: install Docker Desktop (or Docker Engine with Compose v2)."; exit 1; }
  docker info >/dev/null 2>&1 || { echo "Docker is not running: start Docker Desktop (or the Docker service) and run this again."; exit 1; }
  echo "== demo: building and starting agent-api + frontend (docker-compose.demo.yml); agent-api builds its synthetic"
  echo "   database inside its container, and the script waits until /health reports it"
  demo_compose up -d --build --wait --wait-timeout "${FOMO_DEMO_TIMEOUT:-300}" || {
    echo "The demo did not become ready. Logs:"
    echo "  docker compose -f docker-compose.demo.yml logs"
    exit 1
  }
  local api="http://localhost:${AGENT_API_PORT:-8000}" web="http://localhost:${FRONTEND_PORT:-3000}"
  if command -v curl >/dev/null 2>&1; then   # the same check from this machine, through the published ports
    local i=0 body
    until body=$(curl -fsS --max-time 5 "$api/health" 2>/dev/null) && [[ "$body" == *'"db_exists":true'* ]] \
          && curl -fsS --max-time 5 "$web/" >/dev/null 2>&1; do   # not -o /dev/null: MSYS_NO_PATHCONV hands that path to a Windows curl as is
      i=$((i + 1))
      if [ "$i" -ge "${FOMO_DEMO_HOST_WAIT:-30}" ]; then
        echo "agent-api ($api/health with db_exists true) or the web app ($web) does not answer from this machine."
        exit 1
      fi
      sleep 1
    done
  else
    echo "== demo: curl not found, so only the containers' own health checks were used"
  fi
  cat <<EOF

demo running: synthetic data and the offline fake LLM, no credentials (README "Demo mode").
  web app : $web
  API     : $api/docs      health: $api/health
  try     : Which Rust database projects gained the most stars in the past 30 days?   (answer with SQL and a table)
            What's the most popular Python package manager?   (clarifying question: reply "GitHub stars")
            What is uv?   (answer from the sample documents)
            Which companies use uv in production?   (refusal)
  stop    : ./scripts/run_all.sh --demo-down
EOF
}

demo_down() {
  echo "== demo: stopping and removing the demo containers (the synthetic database lives in agent-api's container)"
  command -v docker >/dev/null 2>&1 || { echo "   docker not found, no containers to stop"; return 0; }
  demo_compose down --remove-orphans || { echo "docker compose down failed (is Docker running?)"; exit 1; }
  echo "demo stopped. Nothing was written on this machine; the images stay for a fast next start. To remove them too:"
  echo "  docker compose -f docker-compose.demo.yml down --rmi local"
}

if [ "${1:-}" = "--demo" ] || [ "${1:-}" = "--demo-down" ]; then
  if [ -f .env ]; then set -a; . ./.env; set +a; fi   # only for AGENT_API_PORT / FRONTEND_PORT; no .env is created
  if [ "$1" = "--demo" ]; then demo_up; else demo_down; fi
  exit 0
fi

# ---- the pipeline -----------------------------------------------------------------------------------------------
[ -f .env ] || cp .env.example .env
set -a; . ./.env; set +a                   # so the checks below see the same values compose will use

if [ "${1:-}" != "--serve" ] && ! [[ "${GITHUB_TOKEN:-}" ]] && [ ! -s secrets/github_token ]; then
  echo "No GitHub token. Put GITHUB_TOKEN=... in .env (git-ignored) or in secrets/github_token."; exit 1
fi

# retrieval: the agent calls the rag-api service, which serves the vector store rag-index builds from the same
# docs.jsonl (FOMO_RETRIEVER=corpus switches back to keyword search over the published files)
export FOMO_RETRIEVER="${FOMO_RETRIEVER:-http}" FOMO_RETRIEVER_URL="${FOMO_RETRIEVER_URL:-http://rag-api:8001}"
if [ "${FOMO_LLM:-vertex}" != "fake" ] && [ -z "${GCP_PROJECT:-}" ] && [ -z "${GEMINI_API_KEY:-}" ] \
   && [ -z "${OPENAI_API_KEY:-}" ]; then
  echo "== no GCP_PROJECT, GEMINI_API_KEY or OPENAI_API_KEY in .env: the agent will use the offline fake LLM (FOMO_LLM=fake)"
  export FOMO_LLM=fake
fi

if [ "${SAMPLE:-0}" = "1" ]; then
  export FOMO_AREAS=/app/config/areas.sample.yaml FOMO_CORPUS_DB_PATH=/app/data/sample/corpus.duckdb FOMO_CORPUS_DIR=/app/data/sample
  # the corpus exports the metrics database next to its own database, so the agent has to read data/sample/fomo.duckdb:
  # its default, data/fomo.duckdb, belongs to the full run and does not exist on a fresh checkout
  export FOMO_DB_PATH=/app/data/sample/fomo.duckdb
  mkdir -p data/sample
  echo "== SAMPLE=1: 2 areas from config/areas.sample.yaml, output under data/sample/ (the agent reads data/sample/fomo.duckdb)"
fi
mkdir -p data/logs data/vector_db

DC="docker compose"
echo "== building every image (corpus, rag, agent, frontend)"
$DC build

if [ "${1:-}" != "--serve" ]; then
  echo "== corpus: preflight (config, token, GitHub API, quota, disk, schema)"
  $DC run --rm corpus check --preflight
  for stage in select ingest process publish; do
    echo "== corpus: $stage"
    $DC run --rm corpus "$stage"
  done
  echo "== corpus: verify (postcheck invariants)"
  $DC run --rm corpus check --post
  echo "== corpus: metrics of this run"
  $DC run --rm corpus metrics || true

  echo "== rag: index ${FOMO_CORPUS_DIR:-/app/data}/docs.jsonl into data/vector_db"
  $DC run --rm rag index --input "${FOMO_CORPUS_DIR:-/app/data}/docs.jsonl"
fi

if [ "${1:-}" != "--serve" ]; then
  echo "== snapshot: dated copy of fomo.duckdb, hot.json, manifest and the vector store, with hashes and the corpus data version"
  # through bash, so that this step does not depend on the file's executable bit. Where the bit is missing (git
  # recorded none for this file until 2026-11-24; a zip download or a file system without modes drops it), a direct
  # ./scripts/snapshot.sh fails with "Permission denied" and stops the run after the data steps, before the stack
  bash ./scripts/snapshot.sh
fi

echo "== serving: rag-api (:${RAG_API_PORT:-8001}) + agent-api (:${AGENT_API_PORT:-8000}) + frontend (:${FRONTEND_PORT:-3000})"
$DC up -d rag-api agent-api frontend
$DC ps

# ---- readiness: running means agent-api answers and the metrics database it was given exists ---------------------
# GET /health names the file agent-api opens (FOMO_DB_PATH) and says whether it is there. The container's own health
# check asks the same question but only shows in `docker compose ps`; here a missing database stops the script.
api="http://localhost:${AGENT_API_PORT:-8000}"
agent_health() {   # agent-api's answer to GET /health; fails while there is none
  local body
  if command -v curl >/dev/null 2>&1; then
    body=$(curl -fsS --max-time 5 "$api/health" 2>/dev/null) || return 1
  else   # no curl on this machine: ask from inside the container (python is part of the agent image)
    body=$($DC exec -T agent-api python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4).read().decode())" 2>/dev/null) || return 1
  fi
  [[ "$body" == *'"db_exists":'* ]] && printf '%s' "$body"
}
deadline=$((SECONDS + ${FOMO_START_TIMEOUT:-180}))
until health=$(agent_health); do
  if [ "$SECONDS" -ge "$deadline" ]; then
    echo "agent-api does not answer on $api/health. Its state and logs: docker compose ps; docker compose logs agent-api"
    exit 1
  fi
  sleep 2
done
db=$(printf '%s' "$health" | sed -n 's/.*"db":"\([^"]*\)".*/\1/p')
if [ "${SAMPLE:-0}" = "1" ] && [ "$db" != "$FOMO_DB_PATH" ]; then
  echo "agent-api answers from ${db:-an unknown database}, not from the sample database $FOMO_DB_PATH."
  echo "  Something else decides its database: a Compose override file, or another stack on port ${AGENT_API_PORT:-8000}."
  exit 1
fi
if [[ "$health" != *'"db_exists":true'* ]]; then
  echo "agent-api is up, but the metrics database it reads does not exist: ${db:-see FOMO_DB_PATH}"
  if [ "${SAMPLE:-0}" = "1" ]; then
    echo "  The sample run exports it: SAMPLE=1 ./scripts/run_all.sh (without --serve)."
  else
    echo "  The pipeline exports it: ./scripts/run_all.sh, or SAMPLE=1 ./scripts/run_all.sh for the 2-area sample."
  fi
  exit 1
fi

# one-off agent commands start their own container, which needs the sample setting too
agent_env=""
if [ "${SAMPLE:-0}" = "1" ]; then
  agent_env="FOMO_DB_PATH=$FOMO_DB_PATH "
  case "${OSTYPE:-}" in msys*|cygwin*) agent_env="MSYS_NO_PATHCONV=1 $agent_env" ;; esac   # Git Bash would rewrite the /app/... path
fi
cat <<EOF

running.
  web app   : http://localhost:${FRONTEND_PORT:-3000}
  API       : $api/docs      health: curl localhost:${AGENT_API_PORT:-8000}/health
  database  : ${db:-see FOMO_DB_PATH}   (the metrics database agent-api answers from)
  retrieval : http://localhost:${RAG_API_PORT:-8001}/docs      health: curl localhost:${RAG_API_PORT:-8001}/health
  ask       : ${agent_env}docker compose run --rm agent ask "What is hot in llm-agents right now?"
  retrieve  : docker compose run --rm rag query "what changed in ollama recently" --top-k 3
  benchmark : ${agent_env}docker compose run --rm agent evaluate --bench benchmark/questions/questions_ms2_kaijie.json --agent workflow
  versions  : ./scripts/snapshot.sh --list
  stop      : docker compose down
EOF
if [ "${SAMPLE:-0}" = "1" ]; then
  echo "  sample    : agent-api answers from the sample database; serve the full data again with ./scripts/run_all.sh --serve"
fi
