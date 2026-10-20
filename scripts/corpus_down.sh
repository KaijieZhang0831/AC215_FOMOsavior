#!/usr/bin/env bash
# Stop the corpus daemon and dashboard. Data in data/ is kept.
set -euo pipefail
cd "$(dirname "$0")/.."
[ -f .env ] || cp .env.example .env
docker compose --env-file .env -f src/corpus/docker-compose.yml --profile daemon --profile dashboard stop corpus-daemon corpus-dashboard
docker compose --env-file .env -f src/corpus/docker-compose.yml --profile daemon --profile dashboard rm -f corpus-daemon corpus-dashboard
echo "stopped. data/corpus.duckdb and data/logs are kept."
