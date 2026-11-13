# MS3 evaluation: deployed vs base vs fine-tuned answer model

Run by Yixuan Xin, 2026-11-11, Vertex AI Pipeline `fomosavior-finetune-20261111211816`
(project `fomo-ivy`, image `training:9ed652f`, branch `ivy-ms3-eval`). Test split: 85 questions of
`benchmark/questions/questions_ms3.json` (`split_v1`), snapshot `fa1124059b1db141`.

## Design

The agent answers in two LLM steps: a **planner** (fixed, the deployed model) decides the behaviour
(answer / partial / clarify / refuse) and writes SQL, then an **answer model** writes the reply from the
query result and retrieved documents. The pipeline swaps only the answer model:

| run | answer model |
|---|---|
| deployed | the production configuration (`LLM_MODEL`) |
| base | gemini-3.5-flash, untuned |
| tuned | gemini-3.5-flash, fine-tuned on 272 train / 38 validation reference answers (3 epochs) |

Each answer is graded twice:

- **Behaviour**: did the agent choose the expected behaviour? Reported strict, and lenient (a clarify
  item also counts when the agent states its definition and answers, which its prompt asks it to do;
  see `benchmark/audit/README.md`, finding 1).
- **Rubric (LLM judge)**: share of `must_address` points covered, and whether any `red_flags` are hit.

Before scoring, the answer key was audited (`benchmark/audit/`): 0/30 factual errors, 8/30 items needing
a fix. The two behaviour relabels (kcc_252, kcc_265 → partial) are applied here; quality results are
also reported without the 8 flagged items.

## What happened in the run

- `build tuning data`, `evaluate deployed`, `evaluate base`: completed.
- `tune`: **succeeded**. Vertex job `7498318557223059456` (gemini-3.5-flash, 272 train / 38 validation
  examples, 3 epochs, 28 steps, 573,919 billable tokens). Validation loss fell from 1.56 to 1.03 and
  validation next-token accuracy rose from 67.1% to 72.5%, with no sign of overfitting. Curves are in W&B
  run `fomo-sft-split_v1-2b3c8e93` (`vertex/*` panels; raw file `docs/ms3/tuning_metrics.jsonl`).
- `evaluate tuned`: **blocked**. It ran at 03:53 UTC on Nov 12, after Gemini access on the project was
  restricted; all 85 calls returned `403 PERMISSION_DENIED`. A direct call to the tuned endpoint on Nov 12
  returns the same 403, so the tuned answer model could not be scored before the deadline.
- During the evaluations Google Cloud restricted Gemini access on the new project (automated policy flag;
  appeal filed). From then on calls returned `403 PERMISSION_DENIED`: 13 deployed items and 20 base items
  have an agent or judge failure. **Every comparison below uses the 65 items that ran cleanly in both
  runs** (paired), so the failures do not bias one side.

## Results (65 paired items)

| | deployed | base |
|---|---|---|
| behaviour, strict | 54% [42, 65] | 55% [43, 67] |
| behaviour, lenient | 58% [46, 70] | 60% [48, 71] |
| answerable items refused (over-refusal) | 29% [18, 43] | 33% [22, 47] |
| rubric coverage, 34 items both answered | **0.24** | **0.18** |
| answers with ≥ 1 red flag (same 34) | 29% | 44% |

95% Wilson intervals in brackets. Full output: `analysis.md` (`analyze_eval.py`).

1. **Answer quality: deployed beats base.** On the 34 items both runs answered, base covers fewer
   must-address points: paired difference −0.063 (bootstrap 95% CI −0.115 to −0.012); base is worse on 9
   items and better on 1. Same result without the 8 audit-flagged items (−0.069 [−0.126, −0.013]).
   This is the baseline a fine-tuned 3.5-flash has to close.
2. **Behaviour accuracy does not measure the answer model.** The planner picks the behaviour, so the
   runs differ only by planner randomness: they chose the same behaviour on 56/65 items, and the
   difference is 3 vs 4 items (McNemar p = 1.00). Fine-tuning the answer model cannot move this metric.
3. **The biggest error is over-refusal, upstream of the answer model.** 14 of 48 answerable items were
   refused by the deployed run, mostly release-content and what-is questions ("the database does not
   collect release notes / licenses"). The corpus has 78,702 release notes and 1,757 READMEs that
   answer them; the planner refuses from the schema before using the retrieved documents.
4. **The lenient score adds 3 items (5 points)** in both runs: clarify items where the agent stated a
   definition and answered, as designed.
5. **Coverage is low overall** (≈0.2): answers often stop at a `LIMIT`ed list and skip points the rubric
   requires (counts per area, burst caveats).

## Limitations

- 65 of 85 items; 34 for the answer-quality comparison. Intervals are wide.
- One run per configuration; the planner's run-to-run variation (14% of behaviours changed) is a lower
  bound on noise.
- The judge is an LLM; its agreement with human grading has not been measured yet.
- The tuned model trained successfully but could not be evaluated (project access restricted; appeal filed).

## Next steps

1. Tuned run: once access is restored, re-run only the tuned evaluation
   (`python -m training evaluate --answer-model projects/535859014716/locations/us/endpoints/5396754912845496320
   --answer-location us`) and add it as a third column
   (`analyze_eval.py report_deployed.json report_base.json report_tuned.json`).
2. Fix the planner's over-refusal (let retrieved release notes / READMEs count as evidence before
   refusing); expected to matter more than fine-tuning.
3. Judge check: hand-grade ~20 answers and report agreement (Cohen's κ).
4. Apply the audit fixes to `questions_ms3.json`.

## Files

| file | content |
|---|---|
| `report_deployed.json`, `report_base.json` | per-item results from the pipeline's evaluate steps |
| `analyze_eval.py` | paired comparison, intervals, confusion table |
| `analysis.md` | its output |
