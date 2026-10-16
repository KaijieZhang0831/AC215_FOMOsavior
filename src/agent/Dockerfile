FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.11.32 /uv /usr/local/bin/uv

WORKDIR /app/src/agent
ENV UV_PROJECT_ENVIRONMENT=/opt/venv PATH="/opt/venv/bin:$PATH"

COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project

COPY agent ./agent
RUN uv sync --locked --no-dev

# repo root: data/ (DuckDB) and benchmark/ are mounted here by compose
WORKDIR /app
ENTRYPOINT ["python", "-m", "agent"]
CMD ["--help"]
