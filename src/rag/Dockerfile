FROM python:3.12-slim

WORKDIR /app

RUN pip install --no-cache-dir uv

COPY pyproject.toml uv.lock ./

RUN uv sync --frozen --no-dev

COPY rag ./rag
COPY knowledge ./knowledge

ENV PATH="/app/.venv/bin:$PATH"
ENV FOMO_CHROMA_PATH=/app/vector_db

# `serve` listens on 8001 unless PORT is set (Cloud Run sets it); index and query need no port
EXPOSE 8001

ENTRYPOINT ["python", "-m", "rag"]

CMD ["--help"]