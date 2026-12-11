FROM python:3.12-slim

WORKDIR /app

RUN pip install --no-cache-dir uv

COPY pyproject.toml uv.lock ./

RUN uv sync --frozen --no-dev

# Put the embedding model (all-MiniLM-L6-v2, about 80 MB) into the image: without it every new container
# downloads it before its first query, which is most of a cold start on Cloud Run.
RUN /app/.venv/bin/python -c "from chromadb.utils import embedding_functions as e; e.DefaultEmbeddingFunction()(['warm up'])"

COPY rag ./rag
COPY knowledge ./knowledge

ENV PATH="/app/.venv/bin:$PATH"
ENV FOMO_CHROMA_PATH=/app/vector_db

# `serve` listens on 8001 unless PORT is set (Cloud Run sets it); index and query need no port
EXPOSE 8001

ENTRYPOINT ["python", "-m", "rag"]

CMD ["--help"]