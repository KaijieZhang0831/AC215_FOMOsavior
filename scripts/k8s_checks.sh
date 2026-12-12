#!/usr/bin/env bash
# Helpers shared by scripts/k8s_local.sh and scripts/deploy_gke.sh: one HTTP request through the app's public
# entry, PASS/FAIL checks, and a background load for the scaling demonstration. Sourced, not run: the caller
# sets BASE (http://<address>, no trailing slash) before it uses call or load_start.

# ---- one HTTP request: sets STATUS, HEADERS and BODY -------------------------------------------------------
# call METHOD PATH [JSON BODY] [extra curl arguments...]
call() {
  local method="$1" path="$2" body="${3-}" out
  shift $(( $# > 3 ? 3 : $# ))
  if [ -n "$body" ]; then
    out=$(printf '%s' "$body" | curl -sS -m 90 -X "$method" -H 'Content-Type: application/json' --data-binary @- \
            -D - -w '\n%{http_code}' "$@" "$BASE$path" 2>&1) || true
  else
    out=$(curl -sS -m 90 -X "$method" -D - -w '\n%{http_code}' "$@" "$BASE$path" 2>&1) || true
  fi
  STATUS="${out##*$'\n'}"
  out="${out%$'\n'*}"
  HEADERS="${out%%$'\r\n\r\n'*}"
  BODY="${out#*$'\r\n\r\n'}"
}

# ---- checks ------------------------------------------------------------------------------------------------
FAILED=0
check() {   # NAME, then a command that succeeds when the check holds
  local name="$1"; shift
  if "$@"; then echo "PASS  $name"; else echo "FAIL  $name"; FAILED=$((FAILED + 1)); fi
}
has() { [[ "$BODY" == *"$1"* ]]; }                      # the last response body contains this text
status_is() { [ "$STATUS" = "$1" ]; }
both() { status_is "$1" && has "$2"; }
header_has() { printf '%s' "$HEADERS" | grep -qi "$1"; }
refused() { ! "$@" >/dev/null 2>&1; }                  # the command fails (a connection that must not work)
json_field() { printf '%s' "$BODY" | sed -n 's/.*"'"$1"'":"\{0,1\}\([^",}]*\)"\{0,1\}.*/\1/p' | head -n 1; }
summary() {
  echo
  if [ "$FAILED" -eq 0 ]; then echo "$1: all checks passed"; else echo "$1: $FAILED check(s) FAILED"; exit 1; fi
}

# ---- load: GET one path again and again in the background, then count the replies by status ---------------
# Only ever used with /healthz (answered by nginx) and /api/health (agent-api's status). Neither asks a model
# anything, so this is safe on a deployment that runs a real model. Never point it at /api/ask.
load_start() {
  case "$1" in /healthz|/api/health) ;; *) echo "load_start: refusing to load $1"; exit 1 ;; esac
  LOAD_FILE="$(mktemp)"; LOAD_STOP="$LOAD_FILE.stop"
  # The loop ends when load_stop says so, and also when the script that started it is gone ($$ is that
  # script, also inside this subshell). A step that fails between load_start and load_stop ends the script
  # (set -e); without the second condition the requests would go on until someone found the process.
  ( while [ ! -f "$LOAD_STOP" ] && kill -0 $$ 2>/dev/null; do
      code="$(curl -s -m 5 -w '\n%{http_code}' "$BASE$1" 2>/dev/null | tail -n 1)" || true
      echo "${code:-000}" >> "$LOAD_FILE"
    done
    [ -f "$LOAD_STOP" ] || rm -f "$LOAD_FILE" ) &
  LOAD_PID=$!
}
load_stop() {   # prints the replies by status; sets LOAD_TOTAL and LOAD_OK
  touch "$LOAD_STOP"; wait "$LOAD_PID" 2>/dev/null || true
  sort "$LOAD_FILE" | uniq -c | sed 's/^ *\([0-9]*\) \(.*\)$/   status \2: \1 replies/'
  LOAD_TOTAL="$(wc -l < "$LOAD_FILE" | tr -d ' ')"; LOAD_OK="$(grep -c '^200$' "$LOAD_FILE" || true)"
  rm -f "$LOAD_FILE" "$LOAD_STOP"
}
all_answered() { [ "$LOAD_TOTAL" -gt 0 ] && [ "$LOAD_OK" = "$LOAD_TOTAL" ]; }
stamp() { date -u '+%Y-%m-%dT%H:%M:%SZ'; }
