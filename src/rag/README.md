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

The index stores repository, domain, document type, title, section, timestamp, and content hash metadata. A query can be restricted by document type, repository and domain (exact match, applied before ranking). There is currently no BM25 retrieval or reranker.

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
uv run python -m rag query "What changed recently?" --doc-type release_note --repo ollama/ollama
uv run python -m rag serve          # HTTP service on http://127.0.0.1:8001, see "Retrieval Service"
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
| `retrieve.py` | Retrieve (optionally filtered) and format relevant contexts |
| `api.py` | HTTP service: `POST /retrieve`, `GET /health`, one log entry per request |
| `logs.py` | JSON log lines on Cloud Run, text elsewhere |
| `fetch_index.py` | Download and unpack the vector store before the service starts (Cloud Run) |

The retrieval interface is:

```python
retrieve(query, top_k=3, doc_type=None, repo_name=None, domain=None)
```

It returns dictionaries containing `text`, `source`, `section`, and `distance`, where smaller cosine distance means greater similarity, plus the fields of the document the chunk came from (`doc_id`, `doc_type`, `title`, `source_url`, `repo_name`, `domain`, `event_time`, `content_hash`, `chunk_index`). Each filter takes one value or a list.

The agent consumes these results through `src/agent/agent/retrieval.py` in two ways: `FOMO_RETRIEVER=rag` calls `retrieve()` in process, and `FOMO_RETRIEVER=http` calls the retrieval service below. Its adapter (`to_chunk`) turns the document fields into the title, link and repository of a citation.

See `retrieval_example.txt` for a real retrieval example.

## Retrieval Service (Milestone 3)

`python -m rag serve` puts the vector store behind an HTTP API (`rag/api.py`, FastAPI). The agent already had the client for it (`HttpRetriever`, selected with `FOMO_RETRIEVER=http`); this is the server. As a separate service, retrieval can be deployed, scaled and monitored on its own, and the agent image does not need Chroma or the embedding model.

### Run it

```bash
# local Python, from src/rag (uses ./vector_db unless FOMO_CHROMA_PATH is set)
uv run python -m rag serve --port 8001

# Docker Compose, from the repository root (uses data/vector_db, built by `rag index`)
docker compose up -d rag-api

# point the agent at it
FOMO_RETRIEVER=http FOMO_RETRIEVER_URL=http://localhost:8001 uv run --project src/agent python -m agent ask "What is DuckDB?"
```

Before it starts listening, `serve` runs one query so the embedding model is loaded (`--no-warmup` skips this). Interactive docs with the JSON schemas are at `/docs`.

### Endpoints

| Endpoint | Input | Output |
|---|---|---|
| `POST /retrieve` | `{"query": "...", "k": 5, "doc_type": ..., "repo_name": ..., "domain": ...}`; only `query` is required, `k` is 1 to 50, each filter is one value or a list | `{"chunks": [...], "took_ms": 12}`, closest chunk first |
| `GET /health` | – | `status` (`ok`, or `empty` when nothing is indexed), `collection`, `chunks`, `embedding`, `index_path`, `index` |

Status codes: `200` with an empty `chunks` list when nothing matches, `422` for an invalid request, `503` when the store or the embedding model fails.

```bash
curl -s localhost:8001/health
curl -s -X POST localhost:8001/retrieve -H 'Content-Type: application/json' \
  -d '{"query": "Which cloud models can Ollama run in v0.40.5?", "k": 1, "doc_type": "release_note"}'
```

```json
{
  "chunks": [
    {
      "text": "Repository: ollama/ollama\nDomain: local-llm\nDocument type: release_note\nTitle: ollama/ollama v0.40.5\n\nWhat's Changed\n\nNew cloud models: clef:cloud and clef-flash:cloud can now run in the cloud.",
      "source": "github",
      "section": "What's Changed",
      "distance": 0.3636,
      "doc_id": "gh_release:2",
      "doc_type": "release_note",
      "title": "ollama/ollama v0.40.5",
      "source_url": "https://github.com/ollama/ollama",
      "repo_name": "ollama/ollama",
      "domain": "local-llm",
      "chunk_index": 0
    }
  ],
  "took_ms": 3
}
```

This response comes from the test fixture index (`tests/conftest.py`), which uses a stand-in embedding; with the real MiniLM model the layout is the same and the distances differ. Some fields (`repo_id`, `event_time`, `content_hash`) are left out here for space.

### Logs and monitoring

Every `POST /retrieve` writes one log entry. On Cloud Run it is a JSON line that Cloud Logging stores as `jsonPayload` (`rag/logs.py`, the same format as `agent-api`); locally it is a text line.

| Field | Meaning |
|---|---|
| `event` | always `retrieve` |
| `k`, `returned` | chunks asked for and chunks found |
| `top_distance` | cosine distance of the best chunk (rising values mean questions the index covers poorly) |
| `latency_ms` | time for embedding the query and searching |
| `filters` | the filters the request used |
| `index` | which index answered: the archive downloaded at startup, or `local` |
| `query_chars` | length of the query (the query text itself is not logged) |
| `error` | why the search failed |

Severity: `ERROR` when the search failed (the client gets `503`), `WARNING` when nothing was found (an empty index, or filters that match nothing), `INFO` otherwise.

```bash
F='resource.type="cloud_run_revision" AND resource.labels.service_name="fomo-rag-api" AND jsonPayload.event="retrieve"'
gcloud logging read "$F" --limit 20                                    # latest requests
gcloud logging read "$F AND severity>=WARNING" --limit 20              # failures and empty results
gcloud logging read "$F AND jsonPayload.latency_ms>2000" --limit 20    # slow searches
```

The agent side is already covered: each `/ask` entry of `agent-api` has `retrieved` (chunks used), `steps_ms.retrieve` and `retrieval_error`.

### Deploy to Cloud Run

```bash
scripts/deploy_rag.sh setup      # once: service account fomo-rag-api with read access to the bucket
scripts/deploy_rag.sh publish    # pack data/vector_db and upload it to gs://<bucket>/rag/vector_db_<UTC time>.tar.gz
scripts/deploy_rag.sh deploy     # build the image (Cloud Build) and deploy fomo-rag-api with the newest index
scripts/deploy_rag.sh url
scripts/deploy_rag.sh connect    # agent-api: FOMO_RETRIEVER=http, FOMO_RETRIEVER_URL=<service URL>
scripts/deploy_rag.sh disconnect # agent-api back to FOMO_RETRIEVER=corpus
```

A Cloud Run container has no mounted `vector_db/`, so with `FOMO_RAG_INDEX_URI` set, `serve` first downloads that archive and unpacks it (`rag/fetch_index.py`). Settings (in the script): region `us-east1`, 2 GiB, 0 to 2 instances, public like `agent-api`, running as its own service account through Application Default Credentials (no key file).

### Tests

`uv run pytest -q tests` runs 44 tests offline: the fixtures replace the MiniLM model with a deterministic hash embedding and use a temporary Chroma directory, so no model is downloaded.

| File | Covers |
|---|---|
| `test_chunker.py` | heading-aware chunking |
| `test_loader.py` | current document versions only, `meta` parsing |
| `test_index.py` | stored metadata, re-indexing without duplicates |
| `test_retrieve.py` | ranking, document fields, filters |
| `test_api.py` | endpoints, validation, log entries per severity |
| `test_fetch_index.py` | index download: unpack, replace, refuse a wrong or unsafe archive |
| `test_agent_contract.py` | the agent's real `HttpRetriever` and `RagRetriever` against this package |

### Status and limits

- **Deployed, with a sample index (2026-11-20).** `scripts/deploy_rag.sh setup` and `deploy` were run on the team project: the service is `fomo-rag-api` on Cloud Run, <https://fomo-rag-api-ob5msenqia-ue.a.run.app>. It serves the index that was already published in the bucket (`rag/vector_db_2026-10-21T0233Z.tar.gz`, from a sample run): `GET /health` reports 7,981 chunks, and `POST /retrieve` with `doc_type=release_note` answers in about 0.6 s with titles and links ([screenshot](../../docs/ms4_evidence/rag_cloudrun_curl.png)). `publish` and `connect` have not been run: the deployed agent still uses its keyword retriever (`FOMO_RETRIEVER=corpus`).
- **Local stack.** `rag-api` is part of the default Compose stack and the agent's default retriever there (`FOMO_RETRIEVER=http`); `scripts/e2e_local.sh` checks the path frontend -> agent-api -> rag-api and runs in CI.
- **Index coverage.** The published corpus the keyword retriever reads (data version `fa1124059b1db141`, 2026-10-28) holds 80,863 current documents: 78,702 release notes, 1,757 READMEs and 404 HN stories. Chunked with the settings above that is 445,116 chunks (397,931 from release notes), about 55 times the deployed sample index, so roughly 2 GB as an archive (estimated from the sample, not measured). That does not fit the service's 2 GiB of memory, where a Cloud Run container also keeps its files. Do not `connect` the public agent until the index covers what its questions need.
- **Cold start.** The image does not contain the embedding model, so each new instance downloads it (about 80 MB) along with the index. The agent's HTTP client waits 10 seconds; a request that hits a cold start can time out, and the agent then answers without retrieved context and records `retrieval_error`.
- **Stale chunks.** Chunk ids include the document's content hash, so when a document changes its old chunks stay in the store until the index is rebuilt from scratch.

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

- Build and publish an index that covers the corpus within the service's memory: all READMEs and HN stories plus each repository's most recent release notes, instead of the full release history. Redeploy with it.
- Put the embedding model into the image so a cold start does not download it.
- Compare the vector retriever with the agent's keyword retriever on the Milestone 3 questions (Hit@k), especially the release-note and "what is" questions the agent currently refuses.
- Remove a document's old chunks when it is re-indexed.
- Expand benchmark coverage across different repositories; compare chunk sizes.
