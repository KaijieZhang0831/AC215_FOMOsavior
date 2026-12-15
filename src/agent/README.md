# agent

Answers questions about the tracked open-source projects with verifiable results: every
number comes from a read-only SQL query over the metrics database the corpus exports or from a
retrieved document (e.g. a project's README), and every answer carries the SQL, the
metric definition, the data window and the sources it used.

```
question ─► retrieve (RAG) ─► plan (LLM) ─► SQL guard + execute ─► answer (LLM) ─► AgentResponse
               optional         answer /       read-only, one retry     short text from     JSON for the
                                partial /      with the error if        the rows + cited    CLI, API and
                                clarify /      the SQL fails            context             benchmark
                                refuse
                     ▲                                                                          │
                     └──────────── short-term memory: last 5 turns per session ◄────────────────┘
```

Both LLM steps see the session's earlier turns: the plan step to resolve a follow-up ("and for Rust?",
"is the second one maintained?") into SQL, the answer step (`prompts.history_block`) to word the reply as a
continuation. A first question gets no history block, so its prompt is the same as without memory.
`questions_ms3_multiturn.json` grades follow-ups: `evaluate` puts each item's earlier turns into the
session before asking the last question.

**Fixed queries** ([`fastpath.py`](agent/fastpath.py)): "Which <area or language> projects gained the most stars
in the past 30 days?" (the homepage's Rising chips, and the question each Browse areas entry fills in) and "How
many repositories are tracked in the <area> area?" skip retrieval and the plan call. The SQL is the website's own
definition (the latest ranking, status hot or seed, one row per repo; an area's repos = distinct repos in
`repo_trends` with status hot, seed or retained, the Browse areas count), runs through `sqlguard` and goes to the
answer step: one model call instead of two. Only a question that is one of the templates, with exactly one area
(its website name, its id, or the same words) or one language the data holds, takes this path; anything else,
including any extra condition, goes to the planner. `trace.route` says which path answered.

**Areas**: the planner sees each area's id, website name and description from `config/areas.yaml`, copied to
`agent/data/areas.yaml` because the image is built from `src/agent` alone (`tests/test_areas.py` fails when the
copy is stale: `cp config/areas.yaml src/agent/agent/data/areas.yaml`), and that an area's repos are counted in
`repo_trends`, never with `repos.domain` (only the first area a repo was filed under).

**Time**: one try of a model call may take 45 s (`llm.TIMEOUT_S`, which the SDK also sends as Vertex's deadline).
A 504 DEADLINE_EXCEEDED is not retried; 429, 500, 502 and 503 are tried twice more (1 s, then 2 s later). All
model calls of one question, retries included, end within 75 s (`llm.REQUEST_BUDGET_S`): each try gets at most
what is left, and none is sent with less than 5 s left (`llm.MIN_CALL_S`). A plan step that runs out ends as an
error; an answer step that runs out leaves the written-out rows (`trace.answer_error`).

`baseline.py` is the one-call comparison point from the proposal (no retrieval, checks or
answer step); `workflow.py` is the agent. The benchmarks score both.

## Measured in production (2026-12-14)

The fixed queries, the area names and the time budget above, on the GKE deployment with the real model
(`gemini-3.8-flash`); each question asked once, before them (`6b7514c`) and after them (`ce23e75`):

| Question | Before | After |
|---|---|---|
| Which AI agent frameworks gained the most stars in the past 30 days? | 134.6 s, then an error: the plan call got Vertex's `504 DEADLINE_EXCEEDED` three times | 8.95 s, answered: route `area_ranking`, one model call |
| How many repositories are tracked in the AI agents and agent frameworks area? | 37.0 s, and wrong: 92, counted with `repos.domain` | 4.24 s, and right: 57, the Browse areas count (route `area_count`) |
| Which Python projects have gained the most stars in the past 30 days? | 28 to 42 s through the planner, once 80 s (questions of this kind on 2026-12-13 and 14) | 8.90 s (route `language_ranking`) |
| What is uv? (not a fixed query) | 9.4 s | 43.3 s: the plan took 3.8 s, then one answer call took 37.3 s on Vertex's side, with the same prompt as before |

One question each, so the times say what happened, not how often: Vertex's latency varies from call to call. Until
the next rollout (2026-12-15) the app logged 37 accepted questions, these included, all between 14:55 and 18:33
UTC on 2026-12-14: 20 took a fixed query (13 area rankings, 3 area counts, 4 language rankings) and 17 the
planner. The median time was 22.1 s over all 37 (each question's `latency_ms` in the agent's log), 9.25 s over
the 20 fixed queries and 27.3 s over the 17 planner questions. Three met a Vertex `504`: two fixed-query answers
fell back to the written-out rows, and one planner question ended in an error.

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

**With Gemini**: `FOMO_LLM=vertex` (default) with `GCP_PROJECT` and your gcloud ADC, set
up as in [`docs/credentials.md`](../../docs/credentials.md#vertex-ai-authentication-adc); the ADC override covers both
`agent` and `agent-api`. Or `FOMO_LLM=gemini` with a `GEMINI_API_KEY` (no GCP project
needed, useful for testing). Drop `FOMO_DB_PATH` to use the real snapshot.

**Without Gemini**: `FOMO_LLM=openai` sends both steps to any OpenAI-compatible API instead, for
when Gemini access is restricted. Set `OPENAI_API_KEY`, `LLM_MODEL` (that provider's model name;
there is no default) and, for a provider other than OpenAI, `OPENAI_BASE_URL`. For example, through
OpenRouter: `OPENAI_BASE_URL=https://openrouter.ai/api/v1 LLM_MODEL=qwen/qwen3-235b-a22b`, with
`LLM_ANSWER_MODEL=moonshotai/kimi-k2` for a different answer model. The timeout, the retries and the
403 circuit breaker work as with Gemini. On Cloud Run: `FOMO_LLM=openai LLM_MODEL=... scripts/deploy_cloudrun.sh
deploy`, with the key in Secret Manager (`openai-api-key`). Nothing changes unless `FOMO_LLM=openai` is
set, and a new model should beat the deployed one on the benchmark before it serves users.

**With the team's retrieval**: `FOMO_RETRIEVER=corpus` reads what the corpus daemon
(`src/corpus`) publishes in `data/`; `FOMO_RETRIEVER=rag` queries the Chroma store built by
`src/rag` (see Interfaces).

| Variable | Default | Meaning |
|---|---|---|
| `FOMO_DB_PATH` | `data/fomo.duckdb` | metrics database exported by the corpus, opened read-only |
| `FOMO_LLM` | `vertex` | `vertex` \| `gemini` \| `openai` \| `fake` |
| `LLM_MODEL` | `gemini-3.8-flash` | model for vertex / gemini; required for openai |
| `GCP_PROJECT`, `GCP_LOCATION` | –, `global` | Vertex AI project and endpoint |
| `LLM_ANSWER_MODEL` | `LLM_MODEL` | model for the answer step only, e.g. the fine-tuned endpoint `projects/<p>/locations/us/endpoints/<id>` ([below](#fine-tuned-answer-model-milestone-3)) |
| `GCP_ANSWER_LOCATION` | `GCP_LOCATION` | Vertex region of `LLM_ANSWER_MODEL` (`us` for the tuned endpoint) |
| `GEMINI_API_KEY` | – | for `FOMO_LLM=gemini` |
| `OPENAI_API_KEY`, `OPENAI_BASE_URL` | –, api.openai.com | for `FOMO_LLM=openai` (e.g. `https://openrouter.ai/api/v1`) |
| `FOMO_RETRIEVER` | `none` | `none` \| `fake` \| `corpus` \| `rag` \| `http` \| `hybrid` (keyword search plus `http`; the setting on Cloud Run and GKE) |
| `FOMO_CORPUS_DIR` | `data` | where `corpus` finds `docs.jsonl` |
| `FOMO_CHROMA_PATH` | `./vector_db` | Chroma store for `rag` (read by `src/rag`) |
| `FOMO_RETRIEVER_URL` | – | RAG service for `http` |
| `FOMO_HYBRID_WEIGHTS` | `1:10` | keyword:vector weights of `hybrid` (the measured default) |
| `FOMO_TODAY` | today | pin "today", e.g. for demos on a frozen snapshot |
| `FOMO_CORS_ORIGINS` | `*` | comma-separated origins allowed to call the API |
| `FOMO_RATE_PER_CLIENT` | `10` (`0` with `FOMO_LLM=fake`) | questions per client address per minute; `0` turns a limit off ([Request limits](#request-limits)) |
| `FOMO_RATE_GLOBAL` | `30` (`0` with `fake`) | questions from all clients per minute |
| `FOMO_DAILY_CAP` | `200` (`0` with `fake`) | questions from all clients per 24 hours |
| `FOMO_FORWARDED_HOPS` | `0` | trusted proxies in front of the API: the client address is taken that many places from the right of `X-Forwarded-For` (`0`: the socket peer) |
| `AGENT_API_PORT` | `8000` | host port for `docker compose up agent-api` |

## Interfaces

The contracts live in `agent/contracts.py`. The adapters in `agent/retrieval.py` read the
other services' formats as they are today, so nobody has to change their output for the
agent.

### Frontend → agent: `POST /ask`

```json
{"question": "Which Rust database projects gained the most stars in the past 30 days?",
 "session_id": null}
```

Returns an `AgentResponse` (full JSON Schema at `/docs`; samples in
[`examples/`](examples/)). Send back the `session_id` from the previous response to keep
the conversation, and call `DELETE /sessions/{id}` for "new chat".

| `behavior` | What to show |
|---|---|
| `answer` | `answer`; `table` (columns + rows) if present; `definition` and `data_window` as "how this was measured"; `sql` behind a "show query" toggle; `sources` as links |
| `partial` | same as `answer`, styled as incomplete: the text says what the data cannot tell |
| `clarify` | `answer` is a question for the user; keep the `session_id` so their reply continues the conversation |
| `refuse` | `answer` explains why the data can't answer |
| `error` | `answer` is a user-facing message; `error` has details for debugging |

Agent-level problems come back as HTTP 200 with `behavior: "error"`, so there is one
response shape to handle. HTTP 422 only means the request itself was invalid (e.g. an
empty question). HTTP 429 means a request limit is reached (below). `GET /health` reports which
LLM, retriever and database are in use.

#### Request limits

Every question costs several LLM calls, so `POST /ask` accepts a limited number
(`agent/ratelimit.py`): per client address per minute, from all clients per minute, and from all
clients per 24 hours. A request over a limit is refused before the agent runs, so it makes no LLM
call:

```
HTTP/1.1 429 Too Many Requests
Retry-After: 42

{"detail": {"error": "rate_limited", "limit": "client", "retry_after_s": 42,
            "message": "You are asking faster than this demo allows. Please try again in 42 seconds."}}
```

`limit` is `client`, `global` or `daily`. The page shows `message`. Each refusal writes one
`rate_limited` log entry (the limit and the wait, not the address). `/health` and `/sessions` are
not limited.

The defaults apply when the API talks to a real model. With `FOMO_LLM=fake` (the demo stack and
the tests) they are off, and a value set in the environment still applies. The counts are in the
process's memory: each replica counts on its own, and a restart resets them. Behind a proxy set
`FOMO_FORWARDED_HOPS` to the number of proxies that append to `X-Forwarded-For`; with `0` every
caller behind the proxy counts as one client, which is stricter, never looser.

### RAG (`src/rag`) → agent

`FOMO_RETRIEVER=rag` calls `rag.retrieve.retrieve(query, top_k)` in process and maps each
result (`text`, `source`, `section`, cosine `distance`) to a `Chunk`: `score = 1 -
distance`, title `source > section`, and an id derived from the content, since the results
carry none. The index also stores each chunk's document fields (`doc_id`, `title`,
`source_url`, `repo_name`, ...); if `retrieve()` passes them on, they become the chunk's
title, link and repo, so the frontend can link each source. The agent needs the `rag`
package for this, e.g.

```bash
FOMO_CHROMA_PATH=src/rag/vector_db FOMO_RETRIEVER=rag \
  uv run --project src/agent --with-editable src/rag python -m agent ask "..."
```

If RAG becomes a service instead, `FOMO_RETRIEVER=http` posts `{"query", "k"}` to
`{FOMO_RETRIEVER_URL}/retrieve` and accepts `{"chunks": [...]}`, `{"results": [...]}` or a
bare list, in the `Chunk` shape or the current `rag.retrieve` shape.

### Data (`src/corpus`) → agent

- **Metrics**: the agent reads the semantic-layer views of `data/fomo.duckdb`, which the corpus
  exports from its own tables at the end of every publish (`src/corpus/corpus/metrics_schema.sql`:
  `repos`, `repo_daily_metrics`, `repo_trends`, `hn_stories`, `packages`, `pypi_daily_downloads`,
  `data_breaks`, …) and tells the LLM which domains are in the data (`agent/schema_context.py`).
  New views must be added there too.
- **Documents**: `FOMO_RETRIEVER=corpus` reads the documents the corpus daemon publishes
  (never its database): `docs.jsonl` (READMEs, release notes, HN threads; one chunk per
  document, `id = doc_id`, clipped to 1,500 characters). This is keyword search; vector
  search over the same documents belongs in `src/rag`.
- **What is hot**: answered with SQL over `repo_trends`, not from `hot.json`. The published
  hot list ranks only the projects the topic search found, so seeds (core projects such as
  llama.cpp) have no rank even when they gain the most stars, and a retrieved list shows
  one area's top 10. The view's notes in `agent/schema_context.py` tell the LLM to keep
  `hot` and `seed`, rank by `stars_30d` and take one row per repo.

### Infrastructure

`agent` and `agent-api` in `docker-compose.yml` share one image and one set of variables
(each passed explicitly, as for every service). Google credentials come from the ADC
override (`docker-compose.adc.example.yml`) or a key in the read-only `secrets/` mount,
never from the image or the repo. `agent-api` listens on port 8000 in the container.

## Tests and evaluation

```bash
cd src/agent && uv run pytest -q tests
```

No network or credentials needed: scripted LLMs drive the workflow (SQL answers, context
answers, partial, clarify/refuse, SQL retry, bad LLM output, retriever failure, memory);
the adapters are tested with the exact formats `src/rag` and `src/corpus` produce; the
API is tested with FastAPI's TestClient; `examples/` is validated against the contract;
and every gold SQL in `questions_ms2.json` runs on the synthetic snapshot.

Two benchmark formats are supported:

```bash
# gold SQL, scored by result rows (see benchmark/README.md for filling and verifying expected results)
docker compose run --rm agent evaluate --agent gold       # sanity check, should be 100%
docker compose run --rm agent evaluate                    # baseline
docker compose run --rm agent evaluate --agent workflow   # this agent

# reference answers + must_address / red_flags (questions_ms2_kaijie.json), scored by
# behavior; --judge also has the LLM grade each answer against the rubric (real LLM only)
docker compose run --rm agent evaluate --bench benchmark/questions/questions_ms2_kaijie.json --agent workflow --judge
```

### Caps on benchmark runs

A benchmark run sends a few hundred model calls in a row (about three per question with `--judge`),
so a run with a real model is capped (`agent/budget.py`):

| Limit | Default | For one run | In the environment |
|---|---|---|---|
| model calls per run | 300 | `--max-llm-calls N` | `FOMO_EVAL_MAX_CALLS` |
| seconds between two calls | 5 | `--min-interval S` | `FOMO_EVAL_MIN_INTERVAL_S` |
| model calls per day (UTC), all runs from this checkout | 300 | – | `FOMO_EVAL_DAILY_CALLS` |

`0` in the environment turns a limit off. A run that reaches a cap stops like a run the provider
refuses (`agent/circuit.py`): it keeps what it scored, the report's `stopped.reason` is
`call_budget`, and the command exits with 3. When the day's budget is used up, a new run sends
nothing. The command prints the limits before it starts, and the report records them and the day's
count under `run_limits`. The day's count is the file `benchmark/results/.llm_calls` (git-ignored);
it does not know about runs from another machine or from the Vertex AI pipeline, which the per-run
cap bounds. With `FOMO_LLM=fake` no limit applies.

## Fine-tuned answer model (Milestone 3)

The workflow makes two kinds of Gemini calls: **plan** (behaviour + SQL, checked by `sqlguard`, retried once)
and **answer** (turn the rows and cited documents into a short answer). [`src/training`](../training/README.md)
tunes `gemini-3.5-flash` on exactly the answer call: each training example is `prompts.answer` filled from a
benchmark item's evidence results, and the reply is the JSON the workflow parses, `{"answer": "..."}`. So the
tuned model drops in without any prompt change:

| step | model |
|---|---|
| plan, SQL retry | `LLM_MODEL` (gemini-3.8-flash) |
| answer | `LLM_ANSWER_MODEL` when set (the tuned endpoint, in `GCP_ANSWER_LOCATION`), else `LLM_MODEL` |

`llm.get_answer_llm()` builds that client, `workflow.run(..., answer_llm=)` uses it for step 4 only, and a failed
or empty answer still falls back to the written-out result (`trace.answer_error`). Clarify and refuse are decided
by the plan step, so they never reach the answer model. `trace.model`, `GET /health` and the `ask` log entry show
`"<plan model> + answer <answer model>"` when the two differ.

```bash
# locally / in compose: set it in .env, or for one run
LLM_ANSWER_MODEL=projects/<p>/locations/us/endpoints/<id> GCP_ANSWER_LOCATION=us \
  uv run --project src/agent --env-file .env python -m agent ask "Which rl-embodied projects gained the most stars?"
# Cloud Run: deploy agent-api with the tuned model writing the answers
LLM_ANSWER_MODEL=projects/<p>/locations/us/endpoints/<id> GCP_ANSWER_LOCATION=us \
  scripts/deploy_cloudrun.sh deploy
```

**Base vs tuned.** Only the answer text differs between answer models, so the comparison is the rubric judge
on the test split: `python -m training evaluate` (as deployed), `--answer-model gemini-3.5-flash` (untuned base),
`--answer-model <endpoint>` (tuned), see [`src/training`](../training/README.md#evaluation-trainingevaluatepy).
Each run goes to W&B named `...-answer-<model>` (`-answer-endpoint-<id>` for the tuned one).

## Latency and comparison with plain LLMs

Every response carries `trace.steps_ms` (retrieve, schema, plan, retry, query, answer); the
CLI prints it and `agent-api` logs one line per request. To compare the agent with plain
models on the same questions:

```bash
uv run --project src/agent --group compare --env-file .env python -m agent compare \
  --plain gemini,gemini_search,claude,openai
```

`gemini_search` is Gemini with Google Search grounding; `claude` uses `ANTHROPIC_API_KEY` or
Claude on Vertex AI; `openai` needs `OPENAI_API_KEY`. Results from 2026-10-19 and what they
show are in [`evidence/`](evidence/README.md).

## Files

| File | Purpose |
|---|---|
| `agent/workflow.py` | the agent workflow |
| `agent/prompts.py` | prompt templates (edit here to iterate on prompts) |
| `agent/contracts.py` | request / response / chunk models shared with other services |
| `agent/llm.py`, `agent/fake_llm.py` | Gemini clients and the offline stand-in |
| `agent/retrieval.py` | retriever interface; fake, corpus, rag and HTTP retrievers; format adapters |
| `agent/memory.py` | short-term conversation memory |
| `agent/api.py` | FastAPI app |
| `agent/sqlguard.py` | static SQL checks + read-only execution |
| `agent/schema_context.py` | what the LLM is told about the database |
| `agent/baseline.py` | one-call baseline agent |
| `agent/evaluate.py`, `agent/rubric.py` | benchmark runner; rubric grading |
| `agent/fakes.py` | synthetic DuckDB snapshot |
| `examples/` | sample `AgentResponse` per behavior, generated with the fake LLM |
