"""Stand-ins for the commands scripts/deploy_gke.sh runs, so its behaviour can be tested with no cloud, no
cluster and no credentials. Each stand-in appends its arguments to one log and answers the way the real tool
would in the situation a test sets up through STUB_* variables. `kubectl kustomize` alone goes to the real
kubectl: rendering the manifests is local and is part of what is tested.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from conftest import REAL_KUBECTL, ROOT

PROJECT = "ac215-508704"                # the project of infra/Pulumi.gke.yaml, which the script deploys to
CONTEXT = f"gke_{PROJECT}_us-east1_fomo"
ADDRESS = "203.0.113.10"        # a documentation address (TEST-NET-3): nothing answers there

GCLOUD = r'''#!/usr/bin/env bash
if [ "${STUB_CRLF:-0}" = 1 ] && [ -z "${STUB_INNER:-}" ]; then   # gcloud on Windows ends its lines with CR LF
  STUB_INNER=1 "$0" "$@" | sed 's/$/\r/'
  exit "${PIPESTATUS[0]}"
fi
echo "gcloud $*" >> "$STUB_LOG"
all=" $* "
if [ -n "${STUB_SUSPENDED_ON:-}" ]; then
  case "$all" in *" $STUB_SUSPENDED_ON "*)
    echo "${STUB_REFUSAL-ERROR: (gcloud) PERMISSION_DENIED: Consumer 'projects/1' has been suspended. reason: CONSUMER_SUSPENDED}" >&2
    exit 1 ;;
  esac
fi
if [ -n "${STUB_NOISE_ON:-}" ]; then   # a command that succeeds and writes something alarming-looking on the way
  case "$all" in *" $STUB_NOISE_ON "*) echo "$STUB_NOISE" >&2 ;; esac
fi
missing() { echo "ERROR: (gcloud) NOT_FOUND: $1" >&2; exit 1; }
case "$all" in
  *" config get-value project "*) echo "${STUB_ACTIVE_PROJECT-ac215-508704}" ;;
  *" auth list "*) echo "${STUB_ACCOUNT-someone@example.com}" ;;
  *" billing projects describe "*) echo "${STUB_BILLING-True}" ;;
  *" projects describe "*) echo "${STUB_PROJECT_STATE-ACTIVE}" ;;
  *" projects get-iam-policy "*) [ "${STUB_VERTEX_IAM:-0}" = 1 ] && echo "roles/aiplatform.user" ;;
  *" run services list "*) printf 'fomo-agent-api\nfomo-frontend\n' ;;
  *" run services get-iam-policy "*) echo "allUsers" ;;
  *" services list "*) printf '%s\n' ${STUB_APIS-artifactregistry.googleapis.com compute.googleapis.com iam.googleapis.com serviceusage.googleapis.com storage.googleapis.com cloudbuild.googleapis.com} ;;
  *" artifacts repositories describe "*) [ "${STUB_NO_REPOSITORY:-0}" = 1 ] && missing repository; echo fomo ;;
  *" artifacts docker images describe "*) [ "${STUB_IMAGES_EXIST:-0}" = 1 ] || missing image ;;
  *" storage cat "*latest.json*)
    [ "${STUB_NO_DATA:-0}" = 1 ] && missing latest.json
    echo '{"data_version": "fa1124059b1db141", "prefix": "gs://fomosavior-dvc-508704/serving/fa1124059b1db141"}' ;;
  *" storage cat "*manifest.json*)
    [ "${STUB_NO_INDEX:-0}" = 1 ] && missing manifest
    echo '{"archive_bytes": 715906405, "chunks": 139307}' ;;
  *" storage ls -l "*) echo " ${STUB_INDEX_BYTES-715906405}  2026-11-21T20:59:35Z  gs://fomosavior-dvc-508704/rag/vector_db_20261121T201024Z.tar.gz" ;;
  *" storage ls "*) echo "${@: -1}" ;;
  *" storage buckets describe "*)
    # the three answers the script must tell apart: there, not there (Google's own wording), and no answer
    [ "${STUB_NO_ANSWER:-}" = bucket ] && { echo "ERROR: (gcloud.storage.buckets.describe) There was a problem refreshing your current auth tokens" >&2; exit 1; }
    [ -f "$STUB_DIR/state-bucket" ] && echo state || { echo "ERROR: (gcloud.storage.buckets.describe) gs://ac215-508704-pulumi-state not found: 404." >&2; exit 1; } ;;
  *" storage buckets create "*) touch "$STUB_DIR/state-bucket" ;;
  # (limits and usage as gcloud prints them: with a decimal point)
  *" compute regions list "*) printf 'CPUS\t%s.0\t0.0\nE2_CPUS\t24.0\t0.0\nIN_USE_ADDRESSES\t%s.0\t1.0\nSSD_TOTAL_GB\t500.0\t80.0\n' "${STUB_CPUS-200}" "${STUB_ADDRESSES-9}" ;;
  *" compute forwarding-rules list "*) [ -n "${STUB_LEFT_RULES:-}" ] && echo "$STUB_LEFT_RULES" ;;
  *" container clusters describe "*)
    [ "${STUB_NO_ANSWER:-}" = cluster ] && { echo "ERROR: (gcloud.container.clusters.describe) There was a problem refreshing your current auth tokens" >&2; exit 1; }
    [ "${STUB_NO_ANSWER:-}" = api-off ] && { echo "ERROR: (gcloud.container.clusters.describe) ResponseError: code=403, message=Kubernetes Engine API has not been used in project ac215-508704 before or it is disabled. Enable it by visiting https://console.developers.google.com/apis/api/container.googleapis.com/overview then retry." >&2; exit 1; }
    [ -f "$STUB_DIR/cluster" ] && echo RUNNING || { echo "ERROR: (gcloud.container.clusters.describe) ResponseError: code=404, message=Not found: projects/ac215-508704/locations/us-east1/clusters/fomo." >&2; exit 1; } ;;
esac
exit 0
'''

KUBECTL = r'''#!/usr/bin/env bash
if [ "${1:-}" = kustomize ]; then exec "$REAL_KUBECTL" "$@"; fi
echo "kubectl $*" >> "$STUB_LOG"
all=" $* "
case "$all" in
  *" create configmap agent-llm "*"--dry-run=client"*)
    for word in "$@"; do case "$word" in --from-literal=FOMO_LLM=*) value="${word#--from-literal=FOMO_LLM=}" ;; esac; done
    printf 'apiVersion: v1\nkind: ConfigMap\nmetadata:\n  name: agent-llm\ndata:\n  FOMO_LLM: %s\n' "$value" ;;
  *" create configmap agent-llm "*)
    for word in "$@"; do case "$word" in --from-literal=FOMO_LLM=*) printf '%s' "${word#--from-literal=FOMO_LLM=}" > "$STUB_DIR/llm" ;; esac; done ;;
  *" get configmap agent-llm "*jsonpath*) cat "$STUB_DIR/llm" 2>/dev/null ;;
  *" get configmap agent-llm "*) [ -f "$STUB_DIR/llm" ] || { echo "Error from server (NotFound)" >&2; exit 1; } ;;
  *" delete pods "*) [ "${STUB_DELETE_FAILS:-0}" = 1 ] && { echo "error: timed out waiting for the condition on pods/agent-api-x" >&2; exit 1; } ;;
  *" get pods -l app=agent-api -o name "*) [ "${STUB_POD_STAYS:-0}" = 1 ] && echo "pod/agent-api-x" ;;
  *" get service frontend "*) printf '%s' "${STUB_ADDRESS-203.0.113.10}" ;;
  *" get deployment frontend "*) printf '2' ;;
  *" apply -f - "*)
    input="$(cat)"
    printf '%s\n---\n' "$input" >> "$STUB_DIR/applied.yaml"
    value="$(printf '%s\n' "$input" | sed -n 's/^  FOMO_LLM: //p' | head -n 1)"     # a ConfigMap agent-llm, if one is applied
    [ -z "$value" ] || printf '%s' "$value" > "$STUB_DIR/llm" ;;
  *" rollout status deployment/"*)
    for d in ${STUB_ROLLOUT_FAILS:-}; do
      case "$all" in *" deployment/$d "*) echo "error: timed out waiting for the condition" >&2; exit 1 ;; esac
    done ;;
  *" exec deployment/rag-api "*) echo "${STUB_CHUNKS-139307}" ;;
  *" exec deployment/agent-api "*printenv*) printf '10\n30\n200\n' ;;
  # agent-api's pod asks rag-api through its Service. STUB_RAG_CUT=1: the way is cut (a selector, a port or a
  # network policy is wrong). STUB_RAG_LATE=N: rag-api's pod is ready, but its Service does not send to it
  # yet, and the first N tries are refused.
  *" exec deploy/agent-api "*rag-api:8001*)
    tried="$(cat "$STUB_DIR/rag-asked" 2>/dev/null || echo 0)"
    echo $((tried + 1)) > "$STUB_DIR/rag-asked"
    if [ "${STUB_RAG_CUT:-0}" = 1 ] || [ "$tried" -lt "${STUB_RAG_LATE:-0}" ]; then
      echo "urllib.error.URLError: <urlopen error [Errno 111] Connection refused>" >&2
      exit 1
    fi ;;
esac
exit 0
'''

CURL = r'''#!/usr/bin/env bash
url="${@: -1}"; method=GET; body=0; strict=0
while [ $# -gt 0 ]; do
  [ "$1" = -X ] && method="$2"
  [ "$1" = "@-" ] && body=1
  [ "$1" = -f ] && strict=1          # curl -f: an HTTP error is a failed command, as with the real curl
  shift
done
[ "$body" = 1 ] && cat > /dev/null
echo "curl $method $url" >> "$STUB_LOG"
rest="${url#*://}"
case "$rest" in */*) path="/${rest#*/}" ;; *) path=/ ;; esac
status=200
reply() { status="$1"; printf 'HTTP/1.1 %s X\r\nContent-Type: text/plain\r\n\r\n%s\n%s' "$1" "$2" "$1"; }
llm="$(cat "$STUB_DIR/llm" 2>/dev/null || echo fake)"
# STUB_AGENT_LATE=N: agent-api's pod is ready, but its Service does not send to it yet. The first N requests
# for /api/health get nginx's 502, the answer of that moment.
late=0
if [ "$path" = /api/health ] && [ -n "${STUB_AGENT_LATE:-}" ]; then
  asked="$(cat "$STUB_DIR/health-asked" 2>/dev/null || echo 0)"
  echo $((asked + 1)) > "$STUB_DIR/health-asked"
  [ "$asked" -lt "$STUB_AGENT_LATE" ] && late=1
fi
case "$path" in
  /healthz) reply 200 ok ;;
  /) reply 200 '<html><script type="module" crossorigin src="/assets/index-abc.js"></script><div id="root"></div></html>' ;;
  /assets/index-abc.js) reply 200 'const base="/api";' ;;
  /api/health)
    if [ "$late" = 1 ]; then reply 502 '<html><h1>502 Bad Gateway</h1></html>'
    else reply 200 "{\"status\":\"ok\",\"llm\":\"$llm\",\"model\":\"m\",\"retriever\":\"${STUB_RETRIEVER-hybrid}\",\"db\":\"/app/data/fomo.duckdb\",\"db_exists\":true}"
    fi ;;
  /api/ask)   # the reply's trace says where the retrieved chunks came from, and whether rag-api was reached
    if [ "${STUB_RAG_CUT:-0}" = 1 ]; then
      reply 200 '{"behavior":"answer","answer":"[fake LLM] The query returned 5 rows.","trace":{"retrieved_ids":["readme:1"],"retrieval_error":"URLError: <urlopen error [Errno 111] Connection refused>"}}'
    else
      reply 200 '{"behavior":"answer","answer":"[fake LLM] The query returned 5 rows.","trace":{"retrieved_ids":["readme:1","release:2"],"retrieval_error":null}}'
    fi ;;
  *) reply 404 'not found' ;;
esac
if [ "$strict" = 1 ] && [ "$status" -ge 400 ]; then exit 22; fi
exit 0
'''

GIT = r'''#!/usr/bin/env bash
case " $* " in
  *" rev-parse --short HEAD "*) echo "${STUB_GIT_COMMIT-abc1234}" ;;
  *" status --porcelain "*) [ -n "${STUB_GIT_DIRTY:-}" ] && echo " M $STUB_GIT_DIRTY" ;;
esac
exit 0
'''

PULUMI = r'''#!/usr/bin/env bash
echo "pulumi [${PULUMI_BACKEND_URL:-}]${PULUMI_CONFIG_PASSPHRASE:+ (with a passphrase)} $*" >> "$STUB_LOG"
case " $* " in
  *" stack select "*"--create"*) ;;
  *" stack select "*)
    [ -n "${STUB_STACK_ERROR:-}" ] && { echo "error: $STUB_STACK_ERROR" >&2; exit 1; }
    [ -f "$STUB_DIR/stack" ] || { echo "error: no stack named 'gke' found" >&2; exit 1; } ;;
  *" destroy "*) rm -f "$STUB_DIR/cluster" ;;
  *" up "*) touch "$STUB_DIR/cluster" "$STUB_DIR/stack" ;;
  *" preview "*) echo "    + 21 to create" ;;
esac
exit 0
'''

PLAIN = r'''#!/usr/bin/env bash
echo "NAME $*" >> "$STUB_LOG"
exit 0
'''

# "This tool is not installed" has to hold on every machine, also on one that has the real tool somewhere on
# its PATH (a laptop after `gcloud components install`, a CI runner with Pulumi preinstalled). Taking the
# stand-in away is not enough then, so the script's own question, `command -v NAME`, is answered here: bash
# reads this file before it runs the script (BASH_ENV).
MISSING = r'''command() {
  if [ "${1:-}" = -v ]; then
    case " ${STUB_MISSING:-} " in *" ${2:-} "*) return 1 ;; esac
  fi
  builtin command "$@"
}
'''


def find_bash() -> str | None:
    """Git Bash on Windows (WSL's bash.exe would run the script inside Linux), plain bash elsewhere."""
    bash = shutil.which("bash")
    if sys.platform != "win32":
        return bash
    if bash and "system32" not in bash.lower() and "windowsapps" not in bash.lower():
        return bash
    git = shutil.which("git")
    candidate = Path(git).parents[1] / "bin/bash.exe" if git else None
    return str(candidate) if candidate and candidate.is_file() else None


BASH = find_bash()


@dataclass
class Run:
    code: int
    out: str                    # stdout and stderr together
    calls: list[str]            # every command the script ran, in order: "gcloud ...", "kubectl ...", ...
    applied: str                # everything piped to `kubectl apply -f -`

    def ran(self, *needles: str) -> list[str]:
        """The calls that contain every one of the given pieces of text."""
        return [c for c in self.calls if all(n in c for n in needles)]

    def by(self, tool: str) -> list[str]:
        """The calls of one tool: by("pulumi"), by("docker"), by("curl") ..."""
        return [c for c in self.calls if c.split(" ", 1)[0] == tool]

    def index(self, *needles: str) -> int:
        found = [i for i, c in enumerate(self.calls) if all(n in c for n in needles)]
        assert found, f"no call with {needles}: {self.calls}"
        return found[0]


class Cloud:
    """One imagined state of the project, and a way to run the script against it."""

    def __init__(self, tmp: Path):
        self.dir = tmp / "stub-state"
        self.bin = tmp / "stub-bin"
        self.dir.mkdir()
        self.bin.mkdir()
        scripts = {"gcloud": GCLOUD, "kubectl": KUBECTL, "curl": CURL, "git": GIT, "pulumi": PULUMI}
        for name in ("uv", "docker", "gke-gcloud-auth-plugin"):
            scripts[name] = PLAIN.replace("NAME", name)
        for name, text in scripts.items():
            path = self.bin / name
            path.write_text(text, encoding="utf-8", newline="\n")
            path.chmod(0o755)
        self.adc = self.dir / "adc.json"
        self.adc.write_text("{}", encoding="utf-8")
        self.missing = self.dir / "missing.sh"
        self.missing.write_text(MISSING, encoding="utf-8", newline="\n")

    # ---- what exists already ----
    def cluster(self, llm: str | None = "fake") -> Cloud:
        (self.dir / "cluster").touch()
        (self.dir / "stack").touch()
        (self.dir / "state-bucket").touch()
        if llm:
            (self.dir / "llm").write_text(llm, encoding="utf-8")
        return self

    @property
    def llm(self) -> str | None:
        path = self.dir / "llm"
        return path.read_text(encoding="utf-8") if path.exists() else None

    # ---- run ----
    def run(self, *args: str, without: tuple[str, ...] = (), adc: bool = True, **env: str) -> Run:
        for name in without:                       # a tool that is not installed
            (self.bin / name).unlink(missing_ok=True)
        log = self.dir / "calls.log"
        log.write_text("", encoding="utf-8")
        (self.dir / "applied.yaml").write_text("", encoding="utf-8")
        empty = self.dir / "home"
        empty.mkdir(exist_ok=True)
        keep = {k: v for k, v in os.environ.items()
                if not k.startswith(("STUB_", "FOMO_", "PULUMI_", "CLOUDSDK_", "GOOGLE_", "GCP_"))
                and k not in ("TAG", "BUILD", "ALLOW_DIRTY", "KUBECONFIG")}
        # the developer's own Google login must not be what makes a test pass: every place the script looks
        # for Application Default Credentials points into the test's folder
        keep.update(PATH=str(self.bin) + os.pathsep + keep.get("PATH", ""), STUB_LOG=log.as_posix(),
                    STUB_DIR=self.dir.as_posix(), REAL_KUBECTL=REAL_KUBECTL or "kubectl",
                    HOME=empty.as_posix(), APPDATA=str(empty), CLOUDSDK_CONFIG=empty.as_posix(),
                    GOOGLE_APPLICATION_CREDENTIALS=self.adc.as_posix() if adc else (self.dir / "none.json").as_posix(),
                    FOMO_SCALE_HOLD="0", BASH_ENV=self.missing.as_posix(), STUB_MISSING=" ".join(without))
        keep.update(env)
        done = subprocess.run([BASH, (ROOT / "scripts/deploy_gke.sh").as_posix(), *args], cwd=ROOT, env=keep,
                              capture_output=True, text=True, timeout=300, stdin=subprocess.DEVNULL,
                              encoding="utf-8", errors="replace")
        calls = [c.strip() for c in log.read_text(encoding="utf-8", errors="replace").splitlines() if c.strip()]
        return Run(done.returncode, done.stdout + done.stderr, calls,
                   (self.dir / "applied.yaml").read_text(encoding="utf-8", errors="replace"))
