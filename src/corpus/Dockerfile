FROM python:3.12-slim

# uv for fast, locked installs. Keep this version >= the uv that wrote uv.lock
COPY --from=ghcr.io/astral-sh/uv:0.11.32 /uv /usr/local/bin/uv

WORKDIR /app/src/corpus
ENV UV_PROJECT_ENVIRONMENT=/opt/venv PATH="/opt/venv/bin:$PATH"

# install dependencies first so this layer is cached when only code changes
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --group dashboard --no-install-project

COPY corpus ./corpus
COPY dashboard ./dashboard
RUN uv sync --locked --no-dev --group dashboard

# run from the repo root so data/ and config/ resolve (both are mounted by compose)
WORKDIR /app
ENTRYPOINT ["python", "-m", "corpus"]
CMD ["run"]
