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
# rag

Turns the documents the corpus publishes (`data/docs.jsonl`: READMEs, release notes, Hacker News threads) into a
searchable **vector store**, and retrieves the chunks closest to a question. In the course template's terms this
is the embeddings half of the **data-processor**. Chunking and indexing live here; the agent consumes the results.

## Run it

From the repo root, after the corpus has published `data/docs.jsonl` (`./scripts/run_all.sh` does both):

```bash
docker compose run --rm rag index                                    # docs.jsonl -> data/vector_db (Chroma)
docker compose run --rm rag index --input /app/data/sample/docs.jsonl   # the 2-area sample instead
docker compose run --rm rag query "what changed in ollama recently" --top-k 3
```

`index` is idempotent: chunk ids are `{doc_id}::{content_hash[:12]}::{position}`, so re-indexing the same
document version upserts in place. Without Docker: `cd src/rag && uv run python -m rag index --input ../../data/docs.jsonl`.

| Variable | Default | Meaning |
|---|---|---|
| `FOMO_CHROMA_PATH` | `./vector_db` (`/app/vector_db` in the container, mounted from `data/vector_db`) | the Chroma persistent directory |

## How it works

| Step | File | Details |
|---|---|---|
| load | `loader.py` | reads `docs.jsonl` line by line, keeps only current versions (`valid_to` is null), parses `meta` if it is a string |
| chunk | `chunker.py` | splits by Markdown headings, then long sections with a sliding window: 1,200 characters, 150 overlap; each chunk keeps its `section` heading |
| index | `index.py` | prepends `Repository / Domain / Document type / Title` to each chunk's text before embedding, stores doc_id, doc_type, repo_name, domain, section, event_time, content_hash as metadata, upserts into collection `fomo_docs` |
| store | `store.py` | Chroma `PersistentClient`, cosine space, Chroma's default embedding function (`all-MiniLM-L6-v2`, ONNX, 384 dimensions, runs locally) |
| retrieve | `retrieve.py` | `retrieve(query, top_k=3)` embeds the question, returns the nearest chunks; `format_context()` renders them as `[Context i] Source / Section / text` |

Single dense channel: no keyword (BM25) channel, no reranker, no metadata filtering yet.

## Interfaces

- In: `data/docs.jsonl` as published by `src/corpus` (fields in [`src/corpus/README.md`](../corpus/README.md), "What you get").
- Out: `retrieve(query, top_k) -> [{"text", "source", "section", "distance"}]` (`distance` is cosine distance,
  lower is closer). The agent maps this to its `Chunk` contract in `src/agent/agent/retrieval.py` (`to_chunk`,
  `score = 1 - distance`) and uses it with `FOMO_RETRIEVER=rag` in the same process; `FOMO_RETRIEVER=http` is
  reserved for a future `POST /retrieve` service. The result carries no `repo_name` or `source_url` yet
  (they are in the embedded text and in the Chroma metadata); adding them is the next step so the frontend
  can link to sources.
- Evidence: [`retrieval_example.txt`](retrieval_example.txt), a real query over an indexed corpus.

`knowledge/*.md` (metric definitions, schema notes, data-quality notes) are copied into the image for reference;
the current index reads `docs.jsonl` only.

## Tests

```bash
cd src/rag && uv run pytest -q tests     # 3 tests: heading-aware chunking, long-section splitting, stable chunk ids
```
