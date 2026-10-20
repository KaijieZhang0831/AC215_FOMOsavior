# End-to-end evidence (small sample)

One complete run of the pipeline on a two-area sample input, recorded on 2026-10-20. Everything here is
real output; only `docs.sample.jsonl` is shortened (five documents, text cut at 600 characters).

| file | what it is |
|---|---|
| `areas.sample.yaml` | the input: 2 areas, 3 topics each, 1 seed project each (the real input is `config/areas.yaml`, 63 areas) |
| `run.log` | the log of the whole run: select → ingest → process → publish → check (about 90 s, 66 GitHub points) |
| `output/ingest_run.txt` | one row per stage with the data version each stage produced or consumed |
| `output/docs.manifest.json` | the data version, file hashes and counts of the published ledger |
| `output/docs.sample.jsonl` | five of the 656 published documents (README, release notes, HN thread) |
| `output/hot.json` | the hot list the select stage produced for the two areas |
| `output/metrics.txt` | the 15 metrics the process stage computed (one expected warning: with only 2 areas one area holds 75 % of the documents) |
| `output/health_check.txt` | the 7 preflight and 14 postcheck invariants |

Reproduce it (needs `GITHUB_TOKEN` in `.env`; writes to `data/sample/`, never to the real corpus). The same
input is checked in as `config/areas.sample.yaml` so the containers can read it:

```bash
SAMPLE=1 ./scripts/run_all.sh                      # corpus pipeline + collector + rag index + API + web app, on the sample
# or only the corpus stages:
export FOMO_AREAS=/app/config/areas.sample.yaml FOMO_CORPUS_DB_PATH=/app/data/sample/corpus.duckdb
for s in select ingest process publish; do docker compose run --rm corpus $s; done; docker compose run --rm corpus check --post
```

The result: 12 projects selected, 656 documents (12 READMEs, 639 release notes, 5 HN threads), data version
`5bf828e5418f2db4`, all checks passed, exit code 0.
