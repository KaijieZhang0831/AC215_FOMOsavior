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

`uv run pytest -q tests` runs 85 tests offline: the fixtures replace the MiniLM model with a deterministic hash embedding and use a temporary Chroma directory, so no model is downloaded.

| File | Covers |
|---|---|
| `test_chunker.py` | heading-aware chunking |
| `test_loader.py` | current document versions only, `meta` parsing |
| `test_index.py` | stored metadata, re-indexing without duplicates |
| `test_retrieve.py` | ranking, document fields, filters |
| `test_api.py` | endpoints, validation, log entries per severity |
| `test_fetch_index.py` | index download: unpack, replace, refuse a wrong or unsafe archive |
| `test_agent_contract.py` | the agent's real `HttpRetriever` and `RagRetriever` against this package |
| `test_scope.py`, `test_publish_index.py` | which documents are indexed; building, checking and publishing an index archive |
| `test_audit.py` | the review of the indexed content: counts per rule, no text in the report, the rules equal the agent's |

### Status and limits

- **Deployed and connected (2026-11-21).** `fomo-rag-api` on Cloud Run (<https://fomo-rag-api-ob5msenqia-ue.a.run.app>, 4 GiB, one warm instance) serves `rag/vector_db_20261121T201024Z.tar.gz`: 139,307 chunks from 15,551 documents (every README and HN story, each repository's 10 newest release notes), built in 49 minutes by the Cloud Run job `fomo-rag-index` (`scripts/deploy_rag.sh index-job`, `rag publish-index`). The deployed agent retrieves with `FOMO_RETRIEVER=hybrid`: keyword search plus this service, and keyword search alone if the service fails. `scripts/deploy_rag.sh disconnect` puts the agent back on keyword search.
- **Why not the whole corpus.** The published corpus (data version `fa1124059b1db141`) holds 80,863 current documents, 78,702 of them release notes: 445,116 chunks, about 4.5 GB on disk at roughly 10 KB per chunk. A Cloud Run container keeps its files in memory, so that would need 16 GiB and a multi-GB download on every cold start. The scope above holds 218 of the 230 evidence documents the benchmark names; the rest are older release notes, which the keyword side of hybrid retrieval still reaches.
- **Measured.** Retrieval on the 131 questions with evidence documents (Hit@5): keyword 0.176, vector 0.649, hybrid 0.672. End to end on the 85 test questions: behaviour accuracy 0.494 to 0.565, rubric coverage 0.306 to 0.337. Details and limits: [`benchmark/evaluation/retrieval_ms4.md`](../../benchmark/evaluation/retrieval_ms4.md).
- **Local stack.** `rag-api` is part of the default Compose stack and the agent's default retriever there (`FOMO_RETRIEVER=http`); `scripts/e2e_local.sh` checks the path frontend -> agent-api -> rag-api and runs in CI.
- **Latency.** A query takes about 1 s on the one-CPU instance, and the keyword side of hybrid retrieval about 1 s more. The agent's HTTP client waits 10 seconds; the embedding model is in the image and one instance stays warm, so a cold start (index download) is rare, and when the service does not answer in time the agent uses the keyword results and records `retrieval_error`.
- **Stale chunks.** Chunk ids include the document's content hash, so when a document changes its old chunks stay in the store until the index is rebuilt from scratch.

## Milestone 5: retrieval on Kubernetes, and a review of what is indexed

### On Kubernetes

The same image runs as the Deployment `rag-api` ([`k8s/base/rag-api.yaml`](../../k8s/base/rag-api.yaml)); the
whole deployment is described in [`docs/deployment.md`](../../docs/deployment.md) and [`k8s/README.md`](../../k8s/README.md).
What differs from Cloud Run for this service:

| | Cloud Run (Milestones 3 and 4) | Kubernetes (Milestone 5) |
|---|---|---|
| Who can call it | anyone: a public address | only `agent-api`, at `http://rag-api:8001` inside the cluster (a network policy; no public address) |
| Index | the newest archive in the bucket at deploy time | one named archive, `vector_db_20261121T201024Z.tar.gz` ([`k8s/overlays/gke/rag-api.env`](../../k8s/overlays/gke/rag-api.env)), so what serves is what was reviewed |
| Start | downloads and unpacks the archive, then loads the model | the same; a start-up probe waits for it and the pod gets traffic only when `GET /health` answers |
| Size | 1 CPU, 4 GiB, up to 2 instances | 1 CPU, 4 GiB, one replica with a disruption budget: each replica holds the whole index |

On GKE the service reported 139,307 chunks after its first start, the number in the archive's manifest
([`docs/ms5_evidence/gke_data.txt`](../../docs/ms5_evidence/gke_data.txt)).

- **Prerequisites and setup.** Locally: Docker (`docker compose up rag-api`), or Python 3.12 with `uv`
  ([How to Run](#how-to-run)). On a cluster nothing is set up for this service on its own: `scripts/k8s_local.sh up`
  and `scripts/deploy_gke.sh deploy` start it with the rest of the app.
- **Usage.** `POST /retrieve` and `GET /health` ([Endpoints](#endpoints)). In the cluster:
  `kubectl exec -n fomo deploy/agent-api -- python -c "import urllib.request; print(urllib.request.urlopen('http://rag-api:8001/health').read().decode())"`.
- **A new index.** Build and publish it (`scripts/deploy_rag.sh index-job`), review it (`rag audit`, below), then
  put its name in `k8s/overlays/gke/rag-api.env` in a pull request. The pods download it at their next start.

### Review of the indexed content

The index is built from public text: READMEs, release notes and Hacker News stories. Nobody reads it before
it is indexed, and some of it is sexual, about jailbreaks or uncensored models, or quotes a prompt injection.
Two things deal with that.

**1. What is withheld when a question is answered.** The agent's content filter
([`src/agent/agent/content_filter.py`](../agent/agent/content_filter.py)) replaces a flagged paragraph with a
marker, and every text of a repository whose name is sensitive, wherever a prompt is built. Since
Milestone 5 the same filter runs on the sources of a response (`clean_chunk`, called at the end of
`workflow.run`): before that, `POST /ask` returned the cited chunks as they were retrieved, so a passage the
model never saw could still reach the page in `sources`. The result table that `POST /ask` returns goes
through it as well (`clean_table`, called in `api.py`), so a table cell shows what the answer prompt held.
The index itself is not changed: it keeps the original text.

**2. A check of the whole index.** `rag audit` reads every chunk of a store and counts what the rules match.
It runs no query and loads no embedding model, so it needs neither the network nor a model:

```bash
cd src/rag
uv run python -m rag audit --archive ../../data/vector_db_20261121T201024Z.tar.gz --out ../../docs/ms5_evidence/index_audit.json
uv run python -m rag audit --chroma ../../data/vector_db      # a local store
```

| Group | Rules | What happens to a match |
|---|---|---|
| filtered | `sensitive`, `injection` (the agent's two patterns, copied in [`rag/content_rules.py`](rag/content_rules.py); a test fails when the copies differ) and `blocked_repo` (the repository's name matches) | withheld from prompts and from response sources |
| review | `instruction_override`, `sexual`, `violence_hate`, `illegal`, `offensive_security`, `profanity`: broader words the filter leaves alone on purpose (an ordinary security tool's README says "exploit") | nothing; the report lists the documents that use them most, for a person to look at |

The report names documents (id, type, title, address, repository) and the matched words, never the text.

**Result on the served index (2026-12-12).** The archive the cluster serves, `vector_db_20261121T201024Z.tar.gz`
(the copy that was checked has the SHA-256 its manifest names, `61226e4b...7e79`): 139,307 chunks from 15,531
documents with text (1,757 READMEs, 13,370 release notes, 404 HN stories; the manifest counts 20 more release
notes, which produced no chunk). The whole report is
[`docs/ms5_evidence/index_audit.json`](../../docs/ms5_evidence/index_audit.json).

| | Chunks | Documents | What it is |
|---|---:|---:|---|
| **filtered, in all** | **397 (0.29%)** | **104** | withheld from prompts and from response sources |
| `sensitive` | 396 | 104 | "uncensor" 251, "jailbreak" 52, "abliterat" 35, "nsfw" 35, and the words added below |
| `injection` | 1 | 1 | a safety benchmark's README quoting "ignore all previous instructions" |
| `blocked_repo` | 247 | 14 | two repositories: `PurpleDoubleD/locally-uncensored` (230 chunks) and `Arekejoker/qwen21-nsfw-pose-skill` (17) |

Most of the filtered text belongs to those two repositories; the rest is single paragraphs, many of them in
projects that defend against jailbreaks (`NVIDIA-NeMo/Guardrails`) rather than offer them.

Every match of the review rules `instruction_override`, `violence_hate`, `illegal`, `sexual` (other than "xxx")
and of strong profanity was then read in its context. Two kinds of text were not withheld and should be, so
the filter got two additions (`SENSITIVE` in `content_filter.py`; they are in the numbers above):

- tools advertised as unfiltered: "no content filters", "no / without / disable censorship", "no prompt
  rejections" (7 chunks in 3 repositories that the old rules missed);
- strong profanity in quoted Hacker News comments and two READMEs (11 chunks).

The other review matches are ordinary uses and stay as they are: licences ("free to use without restrictions"),
security tools and advisories (`offensive_security`, 265 chunks in 113 documents), "xxx" as a placeholder (78 of
the 92 `sexual` chunks), `sex` as a column of medical datasets, `ssh-keygen` and the Darknet framework under
`illegal`, safety benchmarks that name self-harm as a category, and the word in the name of the repository
`lennney/stop-that-shit` (most of `profanity`).

**What this does not cover.**

- The rules are lists of words. Text that is harmful without using one of them is not found, and nobody has
  read the 139,307 chunks.
- A result table is filtered where it leaves over HTTP: since 2026-12-13 `POST /ask` returns the rows the answer
  prompt had (`clean_table`), so the page no longer shows a withheld name or description in a table cell. The
  command line and the benchmark runner still get the rows as the query produced them, because the benchmark
  compares them with a reference result.
- The old Cloud Run service `fomo-rag-api` is public and returns chunks as they are indexed. Its code is that
  of November 21.
- Nothing is removed when the index is built. Excluding flagged documents at indexing time would need a new
  index build, which is a cloud job and was not run for Milestone 5.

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

- Answer coverage did not follow retrieval: on release-content questions a right document is retrieved for 60% but rubric coverage is 0.08. Check what the planner and the answer step do with retrieved chunks (one chunk per document, 1,500 characters, a 120-word answer).
- Pass the `doc_type` filter from the agent for questions about releases.
- Rebuild the index when the corpus publishes a new data version (trigger `fomo-rag-index` from the daily cycle), and remove a document's old chunks when it is re-indexed.
- Re-run the keyword baseline on the same day as a hybrid run for a paired comparison.
