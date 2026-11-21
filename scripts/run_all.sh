#!/usr/bin/env bash
# One command, the whole pipeline, each step in its own container:
#   corpus: select -> ingest -> process -> publish -> verify   (hot projects per area, their texts, metrics, data version;
#                                                               publish also exports data/fomo.duckdb, the metrics views the agent queries)
#   rag index                                                  (docs.jsonl -> Chroma vector store in data/vector_db)
#   agent-api + frontend                                       (http://localhost:3000, API on :8000)
#
#   ./scripts/run_all.sh              full run on config/areas.yaml (63 areas; the first corpus pass takes ~1-2 h)
#   SAMPLE=1 ./scripts/run_all.sh     same pipeline on the 2-area sample (config/areas.sample.yaml, ~2 min, ~70 GitHub points)
#   ./scripts/run_all.sh --serve      skip the data steps, just (re)start agent-api + frontend on what is in data/
#   ./scripts/run_all.sh --demo       no GitHub token, no Google credentials: agent-api + frontend on synthetic data with
#                                     the offline fake LLM (docker-compose.demo.yml, the stack CI's end-to-end tests
#                                     use); prints the URLs once both answer
#   ./scripts/run_all.sh --demo-down  stop the demo and remove its containers (its synthetic database goes with them)
#
# Needs Docker with Compose v2 and GITHUB_TOKEN in .env (or secrets/github_token). Without Google credentials
# (GCP_PROJECT + ADC, or GEMINI_API_KEY) the agent runs with the offline fake LLM so the stack still comes up.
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
if [ "${FOMO_LLM:-vertex}" != "fake" ] && [ -z "${GCP_PROJECT:-}" ] && [ -z "${GEMINI_API_KEY:-}" ]; then
  echo "== no GCP_PROJECT or GEMINI_API_KEY in .env: the agent will use the offline fake LLM (FOMO_LLM=fake)"
  export FOMO_LLM=fake
fi

if [ "${SAMPLE:-0}" = "1" ]; then
  export FOMO_AREAS=/app/config/areas.sample.yaml FOMO_CORPUS_DB_PATH=/app/data/sample/corpus.duckdb FOMO_CORPUS_DIR=/app/data/sample
  mkdir -p data/sample
  echo "== SAMPLE=1: 2 areas from config/areas.sample.yaml, output under data/sample/"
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
  ./scripts/snapshot.sh
fi

echo "== serving: rag-api (:${RAG_API_PORT:-8001}) + agent-api (:${AGENT_API_PORT:-8000}) + frontend (:${FRONTEND_PORT:-3000})"
$DC up -d rag-api agent-api frontend
$DC ps
cat <<EOF

running.
  web app   : http://localhost:${FRONTEND_PORT:-3000}
  API       : http://localhost:${AGENT_API_PORT:-8000}/docs      health: curl localhost:${AGENT_API_PORT:-8000}/health
  retrieval : http://localhost:${RAG_API_PORT:-8001}/docs      health: curl localhost:${RAG_API_PORT:-8001}/health
  ask       : docker compose run --rm agent ask "What is hot in llm-agents right now?"
  retrieve  : docker compose run --rm rag query "what changed in ollama recently" --top-k 3
  benchmark : docker compose run --rm agent evaluate --bench benchmark/questions/questions_ms2_kaijie.json --agent workflow
  versions  : ./scripts/snapshot.sh --list
  stop      : docker compose down
EOF
