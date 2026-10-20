#!/usr/bin/env bash
# Open the monitoring dashboard (starts it if needed): http://localhost:8501
set -euo pipefail
cd "$(dirname "$0")/.."
[ -f .env ] || cp .env.example .env
docker compose --env-file .env -f src/corpus/docker-compose.yml --profile dashboard up -d corpus-dashboard
URL="http://localhost:8501"
echo "dashboard: $URL"
command -v xdg-open >/dev/null && xdg-open "$URL" >/dev/null 2>&1 || \
command -v open     >/dev/null && open "$URL"     >/dev/null 2>&1 || \
command -v start    >/dev/null && start "$URL"    >/dev/null 2>&1 || true
