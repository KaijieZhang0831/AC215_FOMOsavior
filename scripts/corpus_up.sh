#!/usr/bin/env bash
# One command: start the corpus daemon (select + ingest + process + publish once a day, forever) and the dashboard.
#   ./scripts/corpus_up.sh            start (or restart after a config change)
#   ./scripts/corpus_down.sh          stop
# Needs Docker with Compose v2 and a GitHub token in .env or secrets/github_token. Everything else is automatic.
# If .env sets CORPUS_IMAGE (e.g. an Artifact Registry image on GCP) the image is pulled, otherwise built here.
set -euo pipefail
cd "$(dirname "$0")/.."

[ -f .env ] || cp .env.example .env
if ! grep -Eq '^GITHUB_TOKEN=.+' .env && [ ! -s secrets/github_token ]; then
  echo "No GitHub token. Put it in .env (GITHUB_TOKEN=...) or in secrets/github_token. Both are git-ignored."
  exit 1
fi
mkdir -p data/logs
DC="docker compose --env-file .env -f src/corpus/docker-compose.yml"

if grep -Eq '^CORPUS_IMAGE=.+' .env; then
  echo "== pulling $(grep -E '^CORPUS_IMAGE=' .env | cut -d= -f2-)"
  $DC pull corpus
  BUILD=""
else
  echo "== building the corpus image"
  $DC build corpus
  BUILD="--build"
fi

echo "== preflight (config, token, GitHub API, quota, disk, schema)"
$DC run --rm corpus check --preflight

echo "== live smoke test (fetch one real project into a temp database, verify cleaning and versioning, delete)"
$DC run --rm corpus selftest

echo "== starting the daemon (preflight -> select -> ingest -> process -> postcheck -> publish, now and then every 24 h) and the dashboard"
$DC --profile daemon --profile dashboard up -d $BUILD corpus-daemon corpus-dashboard

cat <<EOF

running.
  dashboard : http://localhost:8501   (on a VM: gcloud compute ssh <vm> -- -L 8501:localhost:8501)
  logs      : $DC logs -f corpus-daemon      (also data/logs/corpus.log)
  status    : $DC run --rm corpus status
  metrics   : $DC run --rm corpus metrics
  export    : ./scripts/corpus_export.sh
  stop      : ./scripts/corpus_down.sh
The first cycle selects projects for every area (~40 min) and then fetches their texts; when GitHub's
hourly quota runs out the daemon waits for the reset and continues. Nothing to do on your side.
EOF
