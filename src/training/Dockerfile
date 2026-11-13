# Training image: the training CLI plus the agent (for `training evaluate`) and the benchmark it trains and
# scores on. Built from the repo root, because it needs src/agent and benchmark/ as well as src/training:
#   docker compose build training            (local)
#   scripts/run_pipeline.sh build            (Cloud Build -> Artifact Registry, for Vertex AI Pipelines)
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.11.32 /uv /usr/local/bin/uv

WORKDIR /app/src/training
ENV UV_PROJECT_ENVIRONMENT=/opt/venv PATH="/opt/venv/bin:$PATH" PYTHONUNBUFFERED=1

# the agent is a path dependency of training (pyproject.toml), so its source comes first
COPY src/agent/pyproject.toml src/agent/uv.lock /app/src/agent/
COPY src/agent/agent /app/src/agent/agent
COPY src/training/pyproject.toml src/training/uv.lock ./
RUN uv sync --locked --no-dev --no-install-project

COPY src/training/training ./training
RUN uv sync --locked --no-dev

# the questions, the frozen split and the frozen evidence results; compose mounts the live folder over this
COPY benchmark/questions /app/benchmark/questions
COPY benchmark/splits /app/benchmark/splits
COPY benchmark/query_results /app/benchmark/query_results

WORKDIR /app
ENTRYPOINT ["python", "-m", "training"]
CMD ["--help"]
