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
