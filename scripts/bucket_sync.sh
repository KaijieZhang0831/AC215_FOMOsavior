#!/usr/bin/env bash
# Share the published data through the team bucket, one immutable folder per data version.
#
#   bucket_sync.sh push [repo]            pipeline VM (fomo-ms2), hourly from cron: if the corpus published a new
#                                         data version, upload it to gs://<bucket>/serving/<data_version>/ and then
#                                         move the pointer gs://<bucket>/serving/latest.json to it
#   bucket_sync.sh pull [repo] [--restart] serving VM (fomo-frontend) and laptops: if latest.json names a version we
#                                         do not have, download it into <repo>/data/ (file by file, atomically);
#                                         --restart then restarts agent-api so it loads the new data
#   bucket_sync.sh list                   the versions in the bucket, newest first
#
# One producer (fomo-ms2), any number of consumers. Folders are never overwritten, so any earlier version can be
# pulled again with  bucket_sync.sh pull [repo] --version <data_version>.  The corpus's daily ledger itself is
# versioned with DVC in gs://<bucket>/dvc/ by the daemon (CORPUS_DVC=1); this script shares the serving files
# derived from it. Credentials: the VM's service account on GCP, `gcloud auth login` on a laptop. No keys in the repo.
set -euo pipefail

BUCKET="${FOMO_BUCKET:-gs://fomosavior-dvc-508704}"
SERVE="$BUCKET/serving"
FILES=(docs.manifest.json hot.json fomo.duckdb dashboard.json docs.jsonl.gz)
PY="$(command -v python3 || command -v python)"
GCLOUD="$(command -v gcloud || command -v gcloud.cmd)"
log() { echo "$(date -u '+%Y-%m-%d %H:%M:%S') $*"; }
field() { "$PY" -c "import json,sys; print(json.load(open(sys.argv[1])).get(sys.argv[2]) or '')" "$1" "$2"; }

cmd="${1:-}"; shift || true
REPO="."; RESTART=0; WANT=""
while [ $# -gt 0 ]; do
  case "$1" in
    --restart) RESTART=1 ;;
    --version) WANT="$2"; shift ;;
    *) REPO="$1" ;;
  esac
  shift
done
DATA="$REPO/data"

push() {
  local man="$DATA/docs.manifest.json"
  [ -f "$man" ] || { log "no $man yet: nothing published"; return 0; }
  local stage; stage="$(mktemp -d)"
  cp "$man" "$stage/docs.manifest.json"                       # freeze the manifest first: it names the version
  local v; v="$(field "$stage/docs.manifest.json" data_version)"
  if [ -z "$v" ]; then   # the daemon also publishes every 15 min while it fetches; only a finished cycle has a version
    log "manifest has no data_version (a mid-cycle publish): not a release, skipped"; rm -rf "$stage"; return 0
  fi
  if "$GCLOUD" storage ls "$SERVE/$v/docs.manifest.json" >/dev/null 2>&1; then
    log "version $v already in $SERVE"; rm -rf "$stage"; return 0
  fi
  for f in hot.json fomo.duckdb dashboard.json; do [ -f "$DATA/$f" ] && cp "$DATA/$f" "$stage/"; done
  [ -f "$DATA/docs.jsonl" ] && gzip -c "$DATA/docs.jsonl" > "$stage/docs.jsonl.gz"
  for p in "$DATA"/*.dvc; do [ -f "$p" ] && cp "$p" "$stage/"; done   # DVC pointers: `dvc pull` works from them
  if ! cmp -s "$man" "$stage/docs.manifest.json"; then
    log "the corpus published again while staging; retry next run"; rm -rf "$stage"; return 0
  fi
  "$GCLOUD" storage cp "$stage"/* "$SERVE/$v/" --quiet
  "$PY" - "$stage/docs.manifest.json" "$v" "$SERVE/$v" "$(git -c safe.directory="*" -C "$REPO" rev-parse --short HEAD 2>/dev/null || echo unknown)" > "$stage/latest.json" <<'EOF'
import json, sys, datetime
m = json.load(open(sys.argv[1]))
print(json.dumps({"data_version": sys.argv[2], "prefix": sys.argv[3], "generated_at": m.get("generated_at"),
                  "n_docs": m.get("n_docs"), "git_commit": sys.argv[4],
                  "published_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")}, indent=2))
EOF
  "$GCLOUD" storage cp "$stage/latest.json" "$SERVE/latest.json" --quiet   # the pointer moves last
  log "published $v ($(field "$stage/docs.manifest.json" n_docs) docs) to $SERVE/$v"
  rm -rf "$stage"
}

pull() {
  local v
  if [ -n "$WANT" ]; then v="$WANT"; else v="$("$GCLOUD" storage cat "$SERVE/latest.json" | "$PY" -c "import json,sys; print(json.load(sys.stdin)['data_version'])")"; fi
  local have=""; [ -f "$DATA/.serving_version" ] && have="$(cat "$DATA/.serving_version")"
  if [ "$v" = "$have" ]; then log "up to date: $v"; return 0; fi
  local inc="$DATA/.incoming_$v"; mkdir -p "$inc"
  "$GCLOUD" storage cp "$SERVE/$v/*" "$inc/" --quiet
  [ -f "$inc/docs.jsonl.gz" ] && gunzip -f "$inc/docs.jsonl.gz"
  local owner; owner="$(stat -c %U "$DATA" 2>/dev/null || true)"
  for f in "$inc"/*; do
    [ -n "$owner" ] && [ "$(id -u)" = 0 ] && chown "$owner" "$f"
    mv -f "$f" "$DATA/$(basename "$f")"                       # rename = atomic per file
  done
  rmdir "$inc"; echo "$v" > "$DATA/.serving_version"
  log "pulled $v (was ${have:-none}) into $DATA"
  if [ "$RESTART" = 1 ]; then
    (cd "$REPO" && docker compose restart agent-api) && log "agent-api restarted on $v"
  fi
}

case "$cmd" in
  push) push ;;
  pull) pull ;;
  list) "$GCLOUD" storage ls "$SERVE/" | sort -r; "$GCLOUD" storage cat "$SERVE/latest.json" 2>/dev/null || true ;;
  *) sed -n '2,16p' "$0"; exit 1 ;;
esac
