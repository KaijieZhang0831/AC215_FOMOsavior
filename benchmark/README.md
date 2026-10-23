# benchmark

Question sets used to score the agent, and the folder its reports go to. Scoring code: `src/agent/agent/evaluate.py`
(gold-SQL sets) and `rubric.py` (reference-answer sets); run with `docker compose run --rm agent evaluate ...`.

| File | Items | Format | Scored by |
|---|---|---|---|
| `record/questions_ms2.json` | 21 questions, 7 categories (ranking, activity, time-window comparison, cross-source, ambiguous → clarify, unanswerable → refuse, data break) | `gold_sql` over the metrics views the corpus exports (`src/corpus/corpus/metrics_schema.sql`), `metric_definition`, `expected_result` (filled on a frozen snapshot, then verified by two people), `snapshot_date` | result rows: behavior matches and the rows match the expected result by value (column names and order ignored, floats to 2 decimals) |
| `record/questions_ms2_zun.json` | 5 gold-SQL questions by Zun Cao (ranking, time-window comparison, cross-source, domain overview) | same as `questions_ms2.json` | same as `questions_ms2.json`; run with `--bench benchmark/record/questions_ms2_zun.json` |
| `record/questions_ms2_ivy.json` | 10 reference-answer questions by Yixuan Xin, same format as `questions_ms2_kaijie.json` | `must_address`, `red_flags`, `intent` | behavior matches; `--judge` grades against the rubric |
| `record/questions_monica_rag.json` | 5 RAG evidence questions by Monica Liu (Ollama documents) | `expected_evidence` per question | Hit@3: `src/rag/scripts/evaluate_monica_rag.py` |
| `record/questions_ms2_kaijie.json` | 43 broad "what is hot / what took off / is X still alive" questions in 10 categories | `reference_answer` (3–6 plain sentences), `must_address`, `red_flags`, `evidence_sql`, `window` | behavior matches; with `--judge` an LLM grades coverage of `must_address` and counts `red_flags` hit |
| `results/` | one JSON per run, `<set>_<agent>_<timestamp>.json`, plus `compare_<timestamp>.{json,md}` from `agent compare` | git-ignored | – |

```bash
docker compose run --rm agent evaluate --agent gold                      # sanity check on the gold set: should score 100 %
docker compose run --rm agent evaluate --agent workflow                  # the agent on the gold set
docker compose run --rm agent evaluate --bench benchmark/record/questions_ms2_kaijie.json --agent workflow --judge
docker compose run --rm agent compare --plain gemini,gemini_search       # agent vs plain / search-grounded Gemini, latency per step
```

Contributions so far: the 21 scaffold questions and the agent's scorer (Nick), 5 gold-SQL questions
(Zun, `questions_ms2_zun.json`; SQL run on synthetic data only), the 43-question reference-answer set (Kaijie). The two formats will be unified once every member has
added a set; `evaluate.py` already accepts both.

Scoring rules: a gold-SQL item's `compare` can set `order_matters`, `ties` (a column: rows tied on it may come in any
order), `required_columns` (only these gold columns must appear in the answer; the others are context),
`float_tolerance` and `note`. Any other key stops the run, so no rule is silently ignored. Every gold SQL in
`questions_ms2.json` is checked against an answer worked out independently from the synthetic data's rules
(`src/agent/tests/test_gold_sql.py`); a tie at a `LIMIT` cutoff is not visible in the result, so verifiers check that
by hand.

Versioning: question files are small text and live in git (`version` and `snapshot_date` inside each file).
What DVC versions is the data a set was answered on: freeze `data/fomo.duckdb` (`dvc add`) before
`evaluate --fill-expected`, tag the commit, and record the corpus `data_version` (`data/docs.manifest.json`)
in the set so any run can be traced to its data.

Open items: `expected_result` in `questions_ms2.json` and `questions_ms2_zun.json` is still `TODO` for every question; fill it on the frozen
snapshot and have two members sign `verified_by`. The metrics database is exported by the corpus (the scaffold
collector was removed on 2026-10-20): it has stars per day, releases, HN stories and the 30-day hot lists for the
corpus's 1,800+ projects, but no PyPI downloads and no push / merged-PR events yet, so the PyPI and activity
questions written against the scaffold currently expect `refuse` or need rewriting against `repo_trends`; the eleven that need data the export does not collect yet (forks, pushes, merged PRs, PyPI downloads, repo creation
dates; seven in `questions_ms2.json`, four in `questions_ms2_zun.json`) carry a `disabled` reason, so `evaluate` skips them (and lists them in the report) until that data is collected. The gold
SQL also still filters on the scaffold's two domain names (`rust-database`, `python-packaging`); the corpus files
repos under its 63 area names (`config/areas.yaml`), so those filters return no rows until the questions are
rewritten against the areas (e.g. `domain = 'llm-inference'`).
