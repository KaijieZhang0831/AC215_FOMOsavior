# RAG snapshot and Monica's benchmark (Milestone 2)

This document describes how to reproduce the local RAG retrieval evidence. It complements `src/rag/README.md`.

## What is already working

- ChromaDB is a local, persistent vector index (`src/rag/vector_db/`).
- The demo indexed 334 cleaned documents into 3,728 chunks (reported in the October 16 local run).
- The RAG code uses 1,200 **characters** per chunk, 150-character overlap, ChromaDB's local default MiniLM-based embeddings (384 dimensions), cosine distance and top-3 search.
- `src/rag/retrieval_example.txt` contains real retrieved text from Ollama release notes and a Hacker News comment.
- `uv run pytest -q` reported 3 passing tests in the local RAG environment.

Do not confuse the 334-document retrieval demo with the much larger upstream corpus.

## Create and verify a dated ChromaDB snapshot

Run these commands **from `src/rag`**:

```bash
uv run python scripts/snapshot.py create --date 2026-10-20
uv run python scripts/snapshot.py verify --date 2026-10-20
```

The script checks all of the following before treating the snapshot as verified:

1. `chroma.sqlite3` passes SQLite's integrity check.
2. The Chroma collection can be opened, and its stored vector dimension is 384.
3. The indexed chunk IDs match the chunks generated from the **frozen copy** of `docs.jsonl` with the recorded chunk parameters. This detects stale/missing/extra chunks.
4. SHA-256 fingerprints of the frozen JSONL and all Chroma files match `manifest.json`.
5. The manifest records the snapshot date, code commit, input-file checksum, a recomputed corpus-content version, embedding settings, counts and paths.

The directory layout is:

```text
src/rag/snapshots/2026-10-20/
    .gitignore       # prevents accidental Git upload of large data
    manifest.json    # SMALL version manifest; commit to Git
    docs.jsonl       # frozen input COPY; local or DVC, not plain Git
    vector_db/       # frozen ChromaDB COPY; local or DVC, not plain Git
    docs.sha256      # older optional checksum created during preparation
    git_commit.txt   # older optional commit record created during preparation
```

The `manifest.json` uses the SHA-256 of the exact input file; the separately recomputed corpus-content version uses the team's documented approach of hashing sorted `(doc_id, content_hash)` pairs. These are **different identifiers** with different purposes.

The snapshot creation command **does not** rebuild, modify or delete the original `vector_db/`.

To query the frozen ChromaDB, from `src/rag`:

```bash
FOMO_CHROMA_PATH="$PWD/snapshots/2026-10-20/vector_db" \
  uv run python -m rag query "What changed in recent Ollama releases?" --top-k 3
```

### Sharing and Docker version binding (important limitation)

A **local** dated copy plus Git-tracked manifest is not a remotely reproducible artifact until the 38 MB Chroma data and frozen `docs.jsonl` are published through the team's DVC remote or other shared object storage. Ask the data/infrastructure owner for the shared versioning destination. Do not upload the raw index through normal `git add .`.

The RAG Dockerfile already sets `FOMO_CHROMA_PATH=/app/vector_db`. For a specific snapshot, the deployment must mount or restore the directory named in the manifest at `/app/vector_db`. Record the snapshot label/version in the Compose configuration or its deployment notes. **The Docker deployment and volume mount have not been verified just by creating this local snapshot.**

## Five independent RAG benchmark questions

Monica's question set is `benchmark/questions_monica_rag.json`. This is deliberately **separate** from the team SQL/agent file `benchmark/questions_ms2.json`.

These five questions are grounded in factual excerpts already present in `src/rag/retrieval_example.txt`. They test the ability of semantic retrieval to return a document chunk that contains specified evidence, not the quality of a generated answer. The current set is an initial, Ollama-focused **smoke-test benchmark** with both GitHub release-note and Hacker News document types; broader repositories should be added later for stronger coverage.

Run from `src/rag`:

```bash
uv run python scripts/evaluate_monica_rag.py --snapshot 2026-10-20
```

The benchmark reports **Evidence Hit@3**: a question passes only if one of its first three retrieved chunks matches the expected source/repository/document type/version *and* contains the expected text evidence. This is stricter than matching a project name alone. Failed questions are printed as `MISS`; **do not claim 5/5 before running the script**.

Detailed local test results are saved to `benchmark/results/monica_rag_2026-10-20.json`. That folder is ignored by Git in the main repository. If the milestone needs a committed small evaluation summary, manually copy the observed counts to the main RAG README after verifying them.

The gold answers are drawn from saved documents, but `verified_by` remains empty until a person reviews each source and confirms the gold answer. Do not fill it in solely because an automated retrieval check passes.

### Example that is easy to explain

Question: **Who made their first contribution to Ollama in version v0.40.5?**

The saved retrieval example contains a `New Contributors` section in the `ollama/ollama` release notes. It mentions **@willietran**. The test checks whether the correct release-note chunk appears among the top three returned contexts.

A successful Hit@3 means the **retrieval step** found the evidence. It does **not** prove that an LLM generated a correct answer. A plain-LLM vs RAG answer comparison requires separate end-to-end experiments after agent integration.

## Milestone 2 Evaluation Results — October 20, 2026

- Snapshot: `2026-10-20`
- Documents: 334
- Chunks: 3,728
- Embedding dimensions: 384
- Snapshot verification: Passed
- RAG unit tests: 3 passed
- Benchmark: 5 questions
- Evidence Hit@3: **5/5 (100%)**

All five questions retrieved the expected supporting evidence within the top three chunks.

This is an initial retrieval test focused on Ollama documents. It does not measure final LLM answer accuracy. We plan to test more repositories and compare against plain LLM responses after integration.