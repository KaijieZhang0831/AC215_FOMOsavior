#!/usr/bin/env bash
# Dated snapshot of everything the serving containers read, so any answer can be traced to its data:
#   data/snapshots/<UTC time>/   fomo.duckdb (corpus export -> agent SQL), hot.json + docs.manifest.json (corpus -> rag
#                                index and the agent's document retrieval), vector_db.tar.gz (rag-index -> rag query), VERSION.json (hashes + corpus
#                                data_version + git commit)
# The corpus's own history is already append-only and dated (data/docs/<day>.jsonl.gz, see src/corpus/README.md).
# run_all.sh calls this at the end of every pipeline run; call it by hand after `corpus publish` or `rag index`.
#   ./scripts/snapshot.sh            take a snapshot
#   ./scripts/snapshot.sh --list     list snapshots and the versions they hold
set -euo pipefail
cd "$(dirname "$0")/.."

if [ "${1:-}" = "--list" ]; then
  for d in data/snapshots/*/; do [ -f "$d/VERSION.json" ] && { echo "== $d"; cat "$d/VERSION.json"; }; done
  exit 0
fi

ts=$(date -u +%Y-%m-%dT%H%MZ)
dir="data/snapshots/$ts"
mkdir -p "$dir"
copied=()
for f in data/fomo.duckdb data/hot.json data/docs.manifest.json; do
  if [ -f "$f" ]; then cp "$f" "$dir/"; copied+=("$(basename "$f")"); fi
done
if [ -d data/vector_db ] && [ -n "$(ls -A data/vector_db)" ]; then
  tar -czf "$dir/vector_db.tar.gz" -C data vector_db; copied+=("vector_db.tar.gz")
fi

sha() { if command -v sha256sum >/dev/null; then sha256sum "$1" | cut -d' ' -f1; else shasum -a 256 "$1" | cut -d' ' -f1; fi; }
corpus_version=$(grep -o '"data_version": *"[^"]*"' data/docs.manifest.json 2>/dev/null | head -1 | sed 's/.*: *"//; s/"//' || true)
commit=$(git rev-parse --short HEAD 2>/dev/null || echo unknown)
{
  echo "{"
  echo "  \"taken_at\": \"$ts\","
  echo "  \"git_commit\": \"$commit\","
  echo "  \"corpus_data_version\": \"${corpus_version:-}\","
  echo "  \"used_by\": {\"fomo.duckdb\": \"corpus export-metrics -> agent, agent-api (SQL)\", \"hot.json + docs.manifest.json\": \"corpus -> rag-index and the agent's document retrieval (FOMO_RETRIEVER=corpus); the agent ranks hot projects from repo_trends in fomo.duckdb\", \"vector_db.tar.gz\": \"rag-index -> rag query\"},"
  echo "  \"sha256\": {"
  first=1
  for f in "${copied[@]}"; do
    [ $first = 1 ] || echo ","
    first=0
    printf '    "%s": "%s"' "$f" "$(sha "$dir/$f")"
  done
  echo; echo "  }"; echo "}"
} > "$dir/VERSION.json"

echo "snapshot: $dir  (corpus data_version ${corpus_version:-n/a}, commit $commit)"
cat "$dir/VERSION.json"
if [ -d .dvc ]; then
  echo "DVC is initialised: pin it with  dvc add $dir && dvc push && git add $dir.dvc && git commit -m 'snapshot $ts'"
else
  echo "Snapshots stay under data/ (git-ignored). To keep them in a bucket: dvc init && dvc remote add -d gcs gs://<bucket>/dvc, then dvc add $dir && dvc push."
fi
