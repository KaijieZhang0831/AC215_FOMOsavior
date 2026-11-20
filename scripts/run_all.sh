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
#
# Needs Docker with Compose v2 and GITHUB_TOKEN in .env (or secrets/github_token). Without Google credentials
# (GCP_PROJECT + ADC, or GEMINI_API_KEY) the agent runs with the offline fake LLM so the stack still comes up.
set -euo pipefail
cd "$(dirname "$0")/.."
export MSYS_NO_PATHCONV=1                  # Git Bash on Windows: keep /app/... container paths as they are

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
