#!/usr/bin/env bash
# One command: start the corpus daemon (rank + fetch once a day, forever) and the dashboard.
#   ./scripts/corpus_up.sh            start (or restart after a config change)
#   ./scripts/corpus_down.sh          stop
# Needs Docker with Compose v2 and GITHUB_TOKEN in .env. Everything else is automatic.
set -euo pipefail
cd "$(dirname "$0")/.."

[ -f .env ] || cp .env.example .env
if ! grep -Eq '^GITHUB_TOKEN=.+' .env && [ ! -s secrets/github_token ]; then
  echo "No GitHub token. Put it in .env (GITHUB_TOKEN=...) or in secrets/github_token. Both are git-ignored."
  exit 1
fi
mkdir -p data/logs

echo "== building the corpus image"
docker compose -f src/corpus/docker-compose.yml build corpus

echo "== preflight (config, token, GitHub API, quota, disk, schema)"
docker compose -f src/corpus/docker-compose.yml run --rm corpus check --preflight

echo "== live smoke test (fetch one real project into a temp database, verify cleaning and versioning, delete)"
docker compose -f src/corpus/docker-compose.yml run --rm corpus selftest

echo "== starting the daemon (preflight -> rank -> fetch -> postcheck, now and then every 24 h) and the dashboard"
docker compose -f src/corpus/docker-compose.yml --profile daemon --profile dashboard up -d --build corpus-daemon corpus-dashboard

cat <<EOF

running.
  dashboard : http://localhost:8501
  logs      : docker compose -f src/corpus/docker-compose.yml logs -f corpus-daemon      (also data/logs/corpus.log)
  status    : docker compose -f src/corpus/docker-compose.yml run --rm corpus status
  checks    : docker compose -f src/corpus/docker-compose.yml run --rm corpus check
  export    : docker compose -f src/corpus/docker-compose.yml run --rm corpus export --out data/docs.jsonl
  stop      : ./scripts/corpus_down.sh
The first cycle ranks 58 areas (~25 min) and then fetches every tracked project's texts; when GitHub's
hourly quota runs out the daemon waits for the reset and continues. Nothing to do on your side.
EOF
