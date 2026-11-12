#!/usr/bin/env bash
# Monitoring as code for agent-api on Cloud Run (Milestone 3): the logs-based metrics and alert policies in
# config/monitoring/. Run from the repo root.
#
#   scripts/setup_monitoring.sh plan     the default: what apply would create or update, and how many log entries
#                                        of the last 7 days each metric's filter matches; changes nothing
#   scripts/setup_monitoring.sh apply    create or update the metrics, then the alert policies; rerun it after
#                                        editing a file (existing ones are updated in place, never duplicated)
#   scripts/setup_monitoring.sh status   which of them exist in the project (read-only)
#
# config/monitoring/metrics/<name>.yaml is the logs-based metric <name>; config/monitoring/policies/*.yaml are
# alert policies, found again by their displayName and the label managed_by=setup_monitoring, so no other metric
# or policy in the project is touched. apply keeps the notification channels a policy already has; set
# ALERT_CHANNELS (comma-separated projects/<p>/notificationChannels/<id>) to replace them. The filters follow the
# JSON lines agent-api logs (src/agent/agent/logs.py, api.py); src/agent/tests/test_monitoring.py checks them.
set -euo pipefail

PROJECT="${GCP_PROJECT:-$(gcloud config get-value project 2>/dev/null)}"
REGION="${REGION:-us-east1}"
AGENT_SVC=fomo-agent-api   # the service the metric filters watch (scripts/deploy_cloudrun.sh)
DIR=config/monitoring
LABEL=setup_monitoring
log() { echo "$(date -u '+%Y-%m-%d %H:%M:%S') $*"; }

[ -n "$PROJECT" ] || { echo "set GCP_PROJECT or run: gcloud config set project <id>"; exit 1; }
[ -d "$DIR/metrics" ] && [ -d "$DIR/policies" ] || { echo "run from the repo root: $DIR not found"; exit 1; }

# gcloud on Windows ends its lines with \r: strip it so names compare equal
metrics_in_project() { gcloud logging metrics list --project "$PROJECT" --format 'value(name)' | tr -d '\r'; }
# "<policy name><TAB><displayName>" of every alert policy carrying our label
managed_policies() {
  gcloud monitoring policies list --project "$PROJECT" --format 'value(name,displayName,userLabels.managed_by)' |
    tr -d '\r' | awk -F '\t' -v label="$LABEL" '$3 == label { print $1 "\t" $2 }'
}
# a file's one-line `displayName: "..."` and `filter: '...'` (test_monitoring.py keeps them on one line)
display_name() { sed -n 's/^displayName: "\(.*\)"$/\1/p' "$1"; }
log_filter() { sed -n "s/^filter: '\(.*\)'\$/\1/p" "$1"; }
# the name of the managed policy called $1 among $2 (managed_policies output), or nothing; stops on duplicates
policy_named() {
  local ids
  ids="$(awk -F '\t' -v title="$1" '$2 == title { print $1 }' <<<"$2")"
  if [ "$(grep -c . <<<"$ids")" -gt 1 ]; then
    echo "several policies named \"$1\" carry managed_by=$LABEL; delete the extra ones first" >&2
    exit 1
  fi
  echo "$ids"
}
# Cloud Monitoring can take a minute to know a logs-based metric that was just created: retry policy changes
retry() {
  local i
  for i in 1 2 3; do
    "$@" && return 0
    [ "$i" -lt 3 ] || return 1
    log "retrying in 30 s" >&2
    sleep 30
  done
}

plan() {
  local metrics policies url f m q op entries n t id
  metrics="$(metrics_in_project)"
  policies="$(managed_policies)"
  url="$(gcloud run services describe "$AGENT_SVC" --region "$REGION" --project "$PROJECT" \
    --format 'value(status.url)' 2>/dev/null | tr -d '\r' || true)"
  log "project $PROJECT, service $AGENT_SVC: ${url:-not found in $REGION, so the metrics will stay empty}"
  for f in "$DIR"/metrics/*.yaml; do
    m="$(basename "$f" .yaml)"
    q="$(log_filter "$f")"
    [ -n "$q" ] || { echo "$f: no one-line filter: '...'" >&2; exit 1; }
    op=create
    if grep -qxF "$m" <<<"$metrics"; then op=update; fi
    # a logs-based metric counts only entries written after it exists: this is what it would have seen
    entries="$(gcloud logging read "$q" --project "$PROJECT" --freshness 7d --limit 1000 --format 'value(insertId)')"
    n="$(grep -c . <<<"$entries" || true)"
    log "metric $m: $op ($n matching log entries in the last 7 days, counting at most 1000)"
    echo "    gcloud logging metrics $op $m --config-from-file=$f --project $PROJECT"
  done
  for f in "$DIR"/policies/*.yaml; do
    t="$(display_name "$f")"
    [ -n "$t" ] || { echo "$f: no one-line displayName: \"...\"" >&2; exit 1; }
    id="$(policy_named "$t" "$policies")"
    if [ -n "$id" ]; then
      log "alert policy \"$t\": update $id (keeping its notification channels)"
      echo "    gcloud monitoring policies update $id --policy-from-file=$f --project $PROJECT"
    else
      log "alert policy \"$t\": create"
      echo "    gcloud monitoring policies create --policy-from-file=$f --project $PROJECT"
    fi
  done
  log "plan only: nothing was changed; scripts/setup_monitoring.sh apply makes these changes"
}

apply() {
  local metrics policies f m t id channels
  metrics="$(metrics_in_project)"
  for f in "$DIR"/metrics/*.yaml; do
    m="$(basename "$f" .yaml)"
    if grep -qxF "$m" <<<"$metrics"; then
      gcloud logging metrics update "$m" --config-from-file="$f" --project "$PROJECT" >/dev/null
      log "metric $m: updated"
    else
      gcloud logging metrics create "$m" --config-from-file="$f" --project "$PROJECT" >/dev/null
      log "metric $m: created"
    fi
  done
  policies="$(managed_policies)"   # the policies come second: their filters name the metrics above
  for f in "$DIR"/policies/*.yaml; do
    t="$(display_name "$f")"
    [ -n "$t" ] || { echo "$f: no one-line displayName: \"...\"" >&2; exit 1; }
    id="$(policy_named "$t" "$policies")"
    if [ -n "$id" ]; then
      # --policy-from-file replaces the whole policy, so carry its channels over unless ALERT_CHANNELS sets them
      channels="${ALERT_CHANNELS:-$(gcloud monitoring policies describe "$id" --project "$PROJECT" \
        --format 'value(notificationChannels.list())' | tr -d '\r')}"
      retry gcloud monitoring policies update "$id" --policy-from-file="$f" --project "$PROJECT" \
        ${channels:+"--set-notification-channels=$channels"} >/dev/null
      log "alert policy \"$t\": updated"
    else
      retry gcloud monitoring policies create --policy-from-file="$f" --project "$PROJECT" \
        ${ALERT_CHANNELS:+"--notification-channels=$ALERT_CHANNELS"} >/dev/null
      log "alert policy \"$t\": created"
    fi
  done
}

status() {
  local metrics policies f m t id state
  metrics="$(metrics_in_project)"
  policies="$(managed_policies)"
  log "project $PROJECT"
  for f in "$DIR"/metrics/*.yaml; do
    m="$(basename "$f" .yaml)"
    if grep -qxF "$m" <<<"$metrics"; then
      log "metric $m: present (Metrics Explorer: logging/user/$m)"
    else
      log "metric $m: missing"
    fi
  done
  for f in "$DIR"/policies/*.yaml; do
    t="$(display_name "$f")"
    id="$(policy_named "$t" "$policies")"
    if [ -n "$id" ]; then
      state="$(gcloud monitoring policies describe "$id" --project "$PROJECT" --format 'value(enabled)' | tr -d '\r')"
      log "alert policy \"$t\": present, enabled=$state ($id)"
    else
      log "alert policy \"$t\": missing"
    fi
  done
}

case "${1:-plan}" in
  plan) plan ;;
  apply) apply ;;
  status) status ;;
  *) sed -n '2,15p' "$0"; exit 1 ;;
esac
