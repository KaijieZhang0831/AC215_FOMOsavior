# FOMOsavior — RAG Retrieval Component

## Overview

This component provides semantic retrieval over unstructured open-source documents, including GitHub READMEs, release notes, and Hacker News discussions.

SQL handles structured numerical questions, while RAG retrieves relevant textual evidence.

## Pipeline

1. **Load:** Read cleaned documents from `data/docs.jsonl`.
2. **Chunk:** Split documents using Markdown headings and overlapping character-based chunks.
3. **Embed:** Convert chunks into 384-dimensional vectors with ChromaDB's local default embedding model (MiniLM-based).
4. **Index:** Store embeddings, text, and metadata in persistent ChromaDB.
5. **Retrieve:** Return the top three most relevant chunks using cosine similarity.

## Configuration

| Setting | Value |
|---|---|
| Chunk size | 1,200 characters |
| Overlap | 150 characters |
| Embedding model | ChromaDB DefaultEmbeddingFunction (MiniLM-based) |
| Embedding dimensions | 384 |
| Database | Persistent ChromaDB |
| Similarity | Cosine |
| Top-k | 3 |

## How to Run

Open a terminal in the repository root and run:

```bash
cd src/rag
uv sync
```

Index the cleaned documents:

```bash
uv run python -m rag index --input ../../data/docs.jsonl
```

Run a retrieval query:

```bash
uv run python -m rag query "What changed in recent Ollama releases?" --top-k 3
```

Run tests:

```bash
uv run pytest -q
```

The ChromaDB location is controlled by `FOMO_CHROMA_PATH`. When running from `src/rag` without this variable, it defaults to `src/rag/vector_db/`.

## Retrieval Example

See `retrieval_example.txt` for a previously generated retrieval result containing three contexts from Ollama release notes and Hacker News discussions.

The retrieved text provides source context that can later be supplied to the LLM agent.

## Current Results

- 334 sample documents
- 3,728 indexed chunks
- 384-dimensional embeddings
- Top-3 semantic retrieval

These results describe a sample corpus, not the full upstream document collection.

## Docker

The RAG component includes a Dockerfile at `src/rag/Dockerfile`.

The Docker image uses `/app/vector_db` for ChromaDB storage. A persistent Docker volume or bind mount is needed to retain this database across container recreation.

End-to-end integration with the complete agent and frontend remains to be verified.

## Data Versioning

Local ChromaDB persistence has been implemented. Formal dated snapshots must additionally associate the vector index with its source document version, embedding configuration, and Git commit.

## Next Steps

- Create and document dated ChromaDB snapshots.
- Integrate retrieved contexts with the LLM agent.
- Add metadata filtering and benchmark retrieval quality.
- Compare chunk sizes and plain-LLM baselines if time permits.