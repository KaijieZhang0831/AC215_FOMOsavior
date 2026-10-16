# agent

Answers questions about the tracked open-source projects with verifiable results: every
number comes from a read-only SQL query over the collector's DuckDB snapshot, and every
answer carries the SQL, the metric definition and the data window it used.

```
question ─► retrieve (RAG) ─► plan (LLM) ─► SQL guard + execute ─► answer (LLM) ─► AgentResponse
               optional         answer /       read-only, one retry     short text from     JSON for the
                                clarify /      with the error if        the rows + cited    CLI, API and
                                refuse         the SQL fails            context             benchmark
                     ▲                                                                          │
                     └──────────── short-term memory: last 5 turns per session ◄────────────────┘
```

`baseline.py` is the one-call comparison point from the proposal (no retrieval, checks or
answer step); `workflow.py` is the agent. The benchmark scores both.

## Run it

Everything below runs from the repo root.

**Offline, no credentials** (synthetic data, fake LLM and fake retrieval):

```bash
uv run --project src/agent python -m agent fake-db          # writes data/fake.duckdb
export FOMO_DB_PATH=data/fake.duckdb FOMO_LLM=fake FOMO_RETRIEVER=fake
uv run --project src/agent python -m agent ask "What is uv?"
uv run --project src/agent python -m agent chat              # multi-turn, uses memory
uv run --project src/agent python -m agent serve             # API on http://127.0.0.1:8000/docs
```

In Docker, put the same three variables in `.env` (see `.env.example`), then
`docker compose run --rm agent ask "..."` or `docker compose up agent-api`.

**With Gemini**: `FOMO_LLM=vertex` plus `GCP_PROJECT` and the service-account key in
`secrets/llm-service-account.json`, or `FOMO_LLM=gemini` with a `GEMINI_API_KEY` (no GCP
project needed, useful for testing). Drop `FOMO_DB_PATH` to use the real snapshot.

| Variable | Default | Meaning |
|---|---|---|
| `FOMO_DB_PATH` | `data/fomo.duckdb` | DuckDB snapshot, opened read-only |
| `FOMO_LLM` | `vertex` | `vertex` \| `gemini` \| `fake` |
| `LLM_MODEL` | `gemini-2.5-flash` | model name for vertex / gemini |
| `GCP_PROJECT`, `GCP_LOCATION` | –, `us-central1` | Vertex AI project |
| `GEMINI_API_KEY` | – | for `FOMO_LLM=gemini` |
| `FOMO_RETRIEVER` | `none` | `none` \| `fake` \| `http` |
| `FOMO_RETRIEVER_URL` | – | RAG service for `FOMO_RETRIEVER=http` |
| `FOMO_TODAY` | today | pin "today", e.g. for demos on a frozen snapshot |
| `FOMO_CORS_ORIGINS` | `*` | comma-separated origins allowed to call the API |
| `AGENT_API_PORT` | `8000` | host port for `docker compose up agent-api` |

## Interfaces

The contracts live in `agent/contracts.py`. Change them only together with the people on
the other side.

### Frontend → agent: `POST /ask`

```json
{"question": "Which Rust database projects gained the most stars in the past 30 days?",
 "session_id": null}
```

Returns an `AgentResponse` (full JSON Schema at `/docs`; one sample per behavior in
[`examples/`](examples/)). Send back the `session_id` from the previous response to keep
the conversation, and call `DELETE /sessions/{id}` for "new chat".

| `behavior` | What to show |
|---|---|
| `answer` | `answer`; `table` (columns + rows) if present; `definition` and `data_window` as "how this was measured"; `sql` behind a "show query" toggle; `sources` as links |
| `clarify` | `answer` is a question for the user; keep the `session_id` so their reply continues the conversation |
| `refuse` | `answer` explains why the data can't answer |
| `error` | `answer` is a user-facing message; `error` has details for debugging |

Agent-level problems come back as HTTP 200 with `behavior: "error"`, so there is one
response shape to handle. HTTP 422 only means the request itself was invalid (e.g. an
empty question). `GET /health` reports which LLM, retriever and database are in use.

### RAG → agent: retriever

The agent needs one thing from retrieval: `retrieve(query, k) -> list[Chunk]`. Either

- implement it in Python (any class with `name` and `retrieve`, see `Retriever` in
  `agent/retrieval.py`) and add it to `get_retriever`, or
- run it as a service: `POST {FOMO_RETRIEVER_URL}/retrieve` with
  `{"query": "...", "k": 5}` returning `{"chunks": [Chunk, ...]}`, and set
  `FOMO_RETRIEVER=http`.

A `Chunk` is `{id, text, source, title?, url?, repo?, score?, metadata}`. Ids must be
stable, because the LLM cites them and the frontend shows the cited chunks as sources.
`agent/data/fake_chunks.json` shows the expected shape. If retrieval fails, the agent
answers without context and records the error in `trace.retrieval_error`.

### Data pipeline → agent

- **Database**: the agent only reads the semantic-layer views in
  `src/collector/collector/schema.sql` (`repos`, `repo_daily_metrics`, `hn_stories`,
  `packages`, `pypi_daily_downloads`, `data_breaks`, …) and describes them to the LLM
  (`agent/schema_context.py`). New views must be added there too.
- **RAG chunks**: preprocessing output should map 1:1 to the `Chunk` fields above.

### Infrastructure

`agent` and `agent-api` in `docker-compose.yml` share one image. Credentials come from
`.env` and the read-only `secrets/` mount (`GOOGLE_APPLICATION_CREDENTIALS`), never
from the image or the repo. `agent-api` listens on port 8000 in the container.

## Tests and evaluation

```bash
cd src/agent && uv run pytest -q tests
```

No network or credentials needed: scripted LLMs drive the workflow (SQL answers, context
answers, clarify/refuse, SQL retry, bad LLM output, retriever failure, memory), the API is
tested with FastAPI's TestClient, `examples/` is validated against the contract, and every
gold SQL in the benchmark runs on the synthetic snapshot.

Benchmark (see the main README for filling and verifying expected results):

```bash
docker compose run --rm agent evaluate --agent gold       # sanity check, should be 100%
docker compose run --rm agent evaluate                    # baseline
docker compose run --rm agent evaluate --agent workflow   # this agent
```

## Files

| File | Purpose |
|---|---|
| `agent/workflow.py` | the agent workflow |
| `agent/prompts.py` | prompt templates (edit here to iterate on prompts) |
| `agent/contracts.py` | request / response / chunk models shared with other services |
| `agent/llm.py`, `agent/fake_llm.py` | Gemini clients and the offline stand-in |
| `agent/retrieval.py` | retriever interface, fake and HTTP retrievers |
| `agent/memory.py` | short-term conversation memory |
| `agent/api.py` | FastAPI app |
| `agent/sqlguard.py` | static SQL checks + read-only execution |
| `agent/schema_context.py` | what the LLM is told about the database |
| `agent/baseline.py` | one-call baseline agent |
| `agent/evaluate.py` | benchmark runner |
| `agent/fakes.py` | synthetic DuckDB snapshot |
| `examples/` | sample `AgentResponse` per behavior, generated with the fake LLM |
