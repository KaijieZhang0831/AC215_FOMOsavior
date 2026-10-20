#!/usr/bin/env bash
# Get the data out: current documents as JSONL (one per line), optionally only those observed since a timestamp.
#   ./scripts/corpus_export.sh                      -> data/docs.jsonl
#   ./scripts/corpus_export.sh 2026-10-15           -> data/docs_since_2026-10-15.jsonl (incremental pull)
# From Python instead:  from corpus.api import docs, hot
set -euo pipefail
cd "$(dirname "$0")/.."
[ -f .env ] || cp .env.example .env
if [ $# -ge 1 ]; then
  docker compose --env-file .env -f src/corpus/docker-compose.yml run --rm corpus export --out "data/docs_since_$1.jsonl" --since "$1"
else
  docker compose --env-file .env -f src/corpus/docker-compose.yml run --rm corpus export --out data/docs.jsonl
fi
