# Answer-key audit of the MS3 test split

**Why.** The deployed / base / fine-tuned comparison scores answers on the 85 agent-written test
questions in `benchmark/questions/questions_ms3.json` (`split_v1`, test). Their expected behaviours,
reference answers and rubrics (`must_address`, `red_flags`) were written and reviewed by agents; the file
itself says *"Human verification pending."* If the answer key or the scorer is wrong, the model
comparison is wrong. This audit checks both before the comparison is run.

Auditor: Yixuan Xin · 2026-11-11 · snapshot `data_version` fa1124059b1db141
(`fomo.duckdb` sha256 `fe37c2c6d1f72bac…`, plus `docs.jsonl.gz` of the same version).

## Method

1. **Sample.** 30 of the 85 test questions, `random.Random(20261106).sample` (list in `audit_results.csv`).
   `kcc_031` was a pilot and is not counted.
2. **Automatic check** (`audit_build.py`). Refuse to run unless the snapshot's `data_version` matches the
   benchmark's; re-run every `evidence_sql` (`as_of` = 2026-10-28, `d.docs` loaded from `docs.jsonl.gz`);
   match every `key_fact` against its query result; flag cut-off lists, exact-name lookups, unmentioned
   bursts and comparative wording. `extended_checks.py` runs the follow-ups (full lists behind a `LIMIT`,
   fuzzy name searches).
3. **Human review** against the data and the README text, not against the rubric (both come from the same
   writer): is the expected behaviour right, are the claims supported, is the answer complete and
   consistent with other items, is `must_address` fair. Verdict: keep / fix / drop.
4. **Scorer check.** Read `src/agent/agent/evaluate.py` to see how each behaviour is scored.

```bash
python benchmark/audit/audit_build.py benchmark/questions/questions_ms3.json <fomo.duckdb> <out_dir> <docs.jsonl.gz>
python benchmark/audit/extended_checks.py benchmark/questions/questions_ms3.json <fomo.duckdb> <out.md> kcc_016 kcc_018 ...
```

## Results (30 of 85)

| measure | result | 95% interval* |
|---|---|---|
| numbers / README quotes that do not match the data | **0 / 30** | 0–8% |
| questions that need a fix | **8 / 30 = 27%** | 16–41% |
| · content fixes (excluding tone) | 7 / 30 = 23% | 13–37% |
| · expected behaviour wrong (mis-scores a correct answer) | 2 / 30 | 2–18% |
| · reference answer incomplete or inconsistent | 4 / 30 | 6–26% |
| · reference answer distorted by a data-collection gap | 1 / 30 | 1–13% |
| · tone only | 1 / 30 | 1–13% |
| drop | 0 / 30 | |

\* Wilson interval with finite-population correction (effective n = n·(N−1)/(N−n), N = 85).

The answer key is right on facts and weaker on judgement (labels, omissions, consistency). Two problems
are not in single questions: the scorer and the data, below.

### The eight fixes

| id | type | problem | fix |
|---|---|---|---|
| kcc_252 | label | Expected `refuse`, but the reference is a partial answer (release cadence as a maintenance proxy); the same question type kcc_098 is `partial`. An answer like the reference is scored wrong. | label `partial` |
| kcc_265 | label | Same as kcc_252 (HN coverage as the proxy for Reddit sentiment). | label `partial` |
| kcc_158 | incomplete | "Who ships the most" skips the 3rd project, OneUptime (114 releases in 90 days), and calls Phoenix next. | list OneUptime 3rd |
| kcc_219 | inconsistent | Caveats PostHog's automated releases but not Effect's 181 monorepo sub-package releases (log covers only ~2–3 weeks); contradicts kcc_158's rubric. | add the same caveat |
| kcc_018 | incomplete | GROMACS is not tracked and the answer does not say so (kcc_031 requires this for Kafka/Flink). | add "not tracked" to answer and rubric |
| kcc_128 | incomplete | Omits Viseron's pace ratio 0.96 from its own SQL result, i.e. that its growth is slowing. | add the pace and the slowdown |
| kcc_318 | data | HN has "SurrealDB 3.0" (2026-02-17) but the newest GitHub release in the data is May 2025: the scraper missed the 3.0 release, so the answer understates recent activity. | cite the HN story; report the gap to the data pipeline |
| kcc_098 | tone | Content correct, but the reply is curt for a user-facing answer. | rephrase helpfully ("we suggest…", "you can…") |

Items kept with notes: kcc_013 (stars_30d vs qlib's total — the answer labels which is which), kcc_208
(rubric stricter than reference, see below), kcc_221 (answering for both Guardrails projects would also be
a good answer — see Finding 1).

## Finding 1 — the scorer is stricter than the system design

For rubric benchmarks, `evaluate.py` line 235 scores the behaviour as

```python
ok = (a.behavior == q["expected_behavior"]) if is_rubric else score(q, a)
```

so a `clarify` item is correct only if the agent asks back. But the agent is told to do the opposite when
one reading is reasonable (`prompts.py` line 36: *"If one definition is clearly most reasonable, answer
with it instead and state it in 'definition'"*). The older `accept_stated_definition` escape (line 157)
is never reached for rubric items, and no `questions_ms3.json` item sets it. In the sample, kcc_035,
kcc_221 and kcc_235 would score a good stated-definition answer as wrong. 11 of the 85 test items are
`clarify`.

**Proposed change** (keeps the strict score, adds a lenient one):

1. `src/agent/agent/baseline.py` line 37 — add `definition: str = ""` to `Answer`.
2. `src/agent/agent/evaluate.py` line 213 — pass `definition=r.definition or ""` from the workflow result.
3. `evaluate.py` near line 235 —
   ```python
   stated = (is_rubric and q["expected_behavior"] == "clarify"
             and a.behavior in ANSWERING and not a.error and bool(a.definition.strip()))
   item["result_lenient"] = "correct" if (ok or stated) else key
   item["definition"] = a.definition          # for human review
   ```
4. Report strict and lenient accuracy side by side; add a test case.

## Finding 2 — data gaps leak into the answer key

- **Missed releases.** SurrealDB 3.0 (above). The reference answer inherits the gap; so would the agent.
- **Zeros that mean "not collected".** `stars_new` is 0 before 2026-10-23 and `pushes` is always 0.
- **Release counts mix habits.** Monorepos (Effect, Phoenix) and automated packages (PostHog) inflate
  counts; ~100-release caps truncate history.
- **`split_v1` grouping.** kcc_398 is grouped as `repo:1/10` (a division in its SQL read as a repo name).

## Other findings

- **`refuse` vs `partial` is inconsistent across the set:** category `unanswerable_partial` has 26
  `refuse` and 23 `partial`. Proposed rule: if the proxy answers the user's underlying concern, `partial`;
  if the user wants one number the data lacks, `refuse` (kcc_317, kcc_335, kcc_475 are right).
- **Rubric stricter than reference:** kcc_208's `must_address` asks for two points its own reference omits.
- **Dilution:** 22 of 85 items are `clarify`/`refuse`, decided before the answer model runs, so the three
  models tie on them. Report the comparison on the 63 `answer` + `partial` items as well as on all 85.
- **Training targets** come from the same writer and share these issues.

## What this changes for the model comparison

1. Apply the eight fixes (or exclude those items) before scoring.
2. Report strict and lenient behaviour accuracy.
3. Report all 85 and the 63 answer + partial items, with intervals.

## Files

| file | content |
|---|---|
| `audit_results.csv` | one row per sampled question: verdict, issue type, issue |
| `audit_build.py` | sample, re-run evidence, check key facts, write the audit packet |
| `extended_checks.py` | follow-up look-ups for flagged questions |
