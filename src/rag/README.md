# FOMOsavior — RAG Retrieval Component

## Overview

This component provides semantic retrieval over unstructured open-source documents, including GitHub READMEs, release notes, and Hacker News discussions.

SQL handles structured numerical questions, while RAG retrieves relevant textual evidence for the agent.

## Pipeline

1. **Load:** Read cleaned documents from `data/docs.jsonl`, retaining current document versions.
2. **Chunk:** Split documents by Markdown headings using overlapping character-based chunks.
3. **Embed:** Generate embeddings using ChromaDB's local default MiniLM-based model.
4. **Index:** Store embeddings, text, and metadata in persistent ChromaDB.
5. **Retrieve:** Return the top-k most relevant chunks using cosine distance.

| Setting | Value |
|---|---|
| Chunk size | 1,200 characters |
| Overlap | 150 characters |
| Embedding model | all-MiniLM-L6-v2 (ChromaDB default) |
| Embedding dimensions | 384 |
| Vector database | ChromaDB |
| Similarity metric | Cosine |
| Default top-k | 3 |
| Collection | `fomo_docs` |

The index stores repository, domain, document type, title, section, timestamp, and content hash metadata. There is currently no BM25 retrieval, reranker, or metadata filtering.

## How to Run

### Docker Compose

From the repository root, after the corpus has published `data/docs.jsonl`:

```bash
docker compose run --rm rag index
docker compose run --rm rag query "What changed in recent Ollama releases?" --top-k 3
```

To index the sample corpus:

```bash
docker compose run --rm rag index --input /app/data/sample/docs.jsonl
```

These are the team's documented Docker Compose commands; end-to-end container integration still requires verification.

### Local Python

From the repository root:

```bash
cd src/rag
uv sync
uv run python -m rag index --input ../../data/docs.jsonl
uv run python -m rag query "What changed in recent Ollama releases?" --top-k 3
uv run pytest -q
```

The `FOMO_CHROMA_PATH` environment variable controls ChromaDB storage. By default, local execution uses `./vector_db`, while the Docker image uses `/app/vector_db`.

## Implementation and Agent Integration

| File | Responsibility |
|---|---|
| `loader.py` | Read and normalize collected documents |
| `chunker.py` | Heading-aware chunking with overlap |
| `index.py` | Generate stable chunk IDs and upsert embeddings |
| `store.py` | Manage persistent ChromaDB |
| `retrieve.py` | Retrieve and format relevant contexts |

The retrieval interface is:

```python
retrieve(query, top_k=3)
```

It returns dictionaries containing `text`, `source`, `section`, and `distance`, where smaller cosine distance means greater similarity.

The agent consumes these results through `src/agent/agent/retrieval.py`, with `FOMO_RETRIEVER=rag` selecting the RAG backend. A separate HTTP retrieval service is not yet implemented.

See `retrieval_example.txt` for a real retrieval example.

## Data Versioning

A dated ChromaDB snapshot, `2026-10-20-v2`, has been created and verified locally.

The snapshot contains a frozen input corpus, vector database files, and a manifest recording checksums, embedding configuration, document counts, and Git commit information.

Snapshot verification includes SQLite integrity, SHA-256 checksums, embedding dimensions, and input-to-index chunk consistency.

The complete snapshot still needs to be published to shared storage for team-wide reproducibility.

See `SNAPSHOT_BENCHMARK.md` for details and reproduction commands.

## Milestone 2 Evaluation

| Metric | Result |
|---|---|
| Documents indexed | 334 |
| Chunks indexed | 3,728 |
| Embedding dimensions | 384 |
| Unit tests | 3 passed |
| Snapshot verification | Passed |
| RAG benchmark questions | 5 |
| Evidence Hit@3 | 5/5 (100%) |

The independent question set is `benchmark/questions_monica_rag.json`. The evaluation script is `scripts/evaluate_monica_rag.py`.

These results measure whether retrieval finds expected supporting evidence, **not the accuracy of LLM-generated answers**. The initial benchmark focuses on Ollama documents.

## Next Steps

- Publish the verified snapshot to shared storage and bind its version to deployment.
- Verify Docker Compose and end-to-end Agent integration.
- Expand benchmark coverage across different repositories.
- Add metadata filtering and compare chunk sizes or plain-LLM baselines.
