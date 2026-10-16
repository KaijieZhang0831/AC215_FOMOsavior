# frontend

React + Vite web app for the agent API (`agent-api` in `docker-compose.yml`).
It sends `POST /ask` with `{question, session_id}` and renders the `AgentResponse`
by `behavior` (see `src/agent/agent/contracts.py`):

| behavior | UI |
|---|---|
| `answer` / `partial` | answer card + result table (if any); evidence panel with definition, data window, SQL (toggle) and sources |
| `clarify` | the agent's question; the user replies in the question box and the `session_id` keeps the conversation |
| `refuse` | why the data can't answer |
| `error` | user-facing message, with `error` details behind a toggle |

"New chat" calls `DELETE /sessions/{id}`.

## Run

With Docker (from the repo root):

```bash
docker compose up agent-api frontend    # http://localhost:3000
```

For development (hot reload), start the agent API in fake mode, then the dev server:

```bash
# terminal 1, repo root
uv run --project src/agent python -m agent fake-db
export FOMO_DB_PATH=data/fake.duckdb FOMO_LLM=fake FOMO_RETRIEVER=fake PYTHONPATH=src/agent
uv run --project src/agent python -m agent serve

# terminal 2
cd src/frontend && npm install && npm run dev   # http://localhost:3000
```

## Files

| File | Purpose |
|---|---|
| `src/App.jsx` | page layout, state, which card to show |
| `src/api.js` | calls to the agent API |
| `src/components/` | one component per block of the Milestone 1 wireframe |
| `src/styles.css` | theme (CSS variables) and layout |
| `Dockerfile` | build with Node, serve the static files with nginx |
