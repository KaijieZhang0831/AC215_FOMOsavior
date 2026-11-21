#!/usr/bin/env bash
# End-to-end check of the local stack, with no credentials: frontend -> agent-api -> rag-api.
#
#   scripts/e2e_local.sh          bring the stack up, ask one question through the API, check the answer path
#   scripts/e2e_local.sh --down   the same, then stop the stack
#
# The LLM is the offline fake (FOMO_LLM=fake) and the metrics database is the synthetic one
# (`agent fake-db`), so the run is free and repeatable. What it checks is the wiring:
#   1. rag-api is healthy and its index holds chunks
#   2. agent-api reports retriever "http", i.e. it is pointed at rag-api
#   3. POST /ask returns an answer whose trace lists chunks retrieved from rag-api
#   4. the frontend serves the web app
# Uses the vector store in data/vector_db. When there is none (a fresh checkout, CI), it first indexes the
# four sample documents in src/rag/tests/fixtures/docs.sample.jsonl, so the run needs no corpus either.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p data/logs data/vector_db
exec > >(tee data/logs/e2e_local.log) 2>&1

export FOMO_LLM=fake
export FOMO_RETRIEVER=http FOMO_RETRIEVER_URL=http://rag-api:8001
DC="docker compose"
QUESTION="${QUESTION:-What changed in recent ollama releases?}"

echo "== synthetic metrics database (data/fake.duckdb)"
# the agent image has no copy of the corpus's metrics schema, so mount it for this one command
$DC run --rm -v "$PWD/src/corpus/corpus/metrics_schema.sql:/tmp/metrics_schema.sql:ro" agent \
  fake-db --schema /tmp/metrics_schema.sql --out data/fake.duckdb --force
export FOMO_DB_PATH=data/fake.duckdb   # set after fake-db, which refuses to overwrite the configured database

if [ ! -f data/vector_db/chroma.sqlite3 ]; then
  echo "== no vector store in data/vector_db: indexing the sample documents"
  $DC run --rm -v "$PWD/src/rag/tests/fixtures/docs.sample.jsonl:/tmp/docs.sample.jsonl:ro" rag \
    index --input /tmp/docs.sample.jsonl
fi

echo "== starting rag-api, agent-api and frontend"
$DC up -d --build rag-api agent-api frontend
$DC ps

echo "== checks (run inside the agent-api container, so the host needs only Docker)"
$DC exec -T -e QUESTION="$QUESTION" agent-api python - <<'PY'
import json, os, sys, time, urllib.request

def call(url, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.status, r.read()

def wait(url, seconds=120):
    deadline = time.monotonic() + seconds
    while True:
        try:
            return call(url)
        except OSError:
            if time.monotonic() > deadline:
                raise
            time.sleep(2)

failed = []
def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail else ""))
    if not ok:
        failed.append(name)

rag = json.loads(wait("http://rag-api:8001/health")[1])
check("rag-api is healthy and indexed", rag.get("status") == "ok" and rag.get("chunks", 0) > 0,
      f"status={rag.get('status')} chunks={rag.get('chunks')}")

agent = json.loads(wait("http://127.0.0.1:8000/health")[1])
check("agent-api uses the retrieval service", agent.get("retriever") == "http", f"retriever={agent.get('retriever')}")

status, body = call("http://127.0.0.1:8000/ask", {"question": os.environ["QUESTION"]})
resp = json.loads(body)
trace = resp.get("trace") or {}
ids = trace.get("retrieved_ids") or []
check("POST /ask answers", status == 200 and bool(resp.get("answer")), f"behavior={resp.get('behavior')}")
check("the answer path retrieved chunks from rag-api", len(ids) > 0 and not trace.get("retrieval_error"),
      f"{len(ids)} chunks, error={trace.get('retrieval_error')}")
print("     first chunks:", ids[:3])

status, body = wait("http://frontend:80/")
check("frontend serves the web app", status == 200 and b"<div id=\"root\"" in body, f"status={status}")

print("\n" + ("E2E FAILED: " + ", ".join(failed) if failed else "E2E OK"))
sys.exit(1 if failed else 0)
PY

if [ "${1:-}" = "--down" ]; then
  echo "== stopping the stack"
  $DC down
fi
