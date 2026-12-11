# Over-refusal work log (MS3 feedback: "Fix the planner so it doesn't reject valid answers")

Running notes for the later write-up. Raw results: `over_refusal_runs/`.

## Problem (MS3 evaluation)

- 14 of 48 answerable test items (29%) were refused by the deployed agent (`analysis.md`); 16 answerable items
  refused in the full deployed run (`report_deployed.json`), mostly release-content and what-is questions.
- The planner refused from the schema ("release notes / licenses are not collected") before using retrieved docs.

## Setup used for every run below

- Gemini `gemini-3.8-flash` (Vertex AI, project `ac215-508704`), `agent evaluate --agent workflow --judge`.
- Retrieval: Cloud Run `fomo-rag-api` (index `vector_db_20261121T201024Z`), `FOMO_RETRIEVER=http`.
- Metrics DB: local `data/fomo.duckdb`.
- "16 items" = the 16 answerable items refused in the MS3 deployed run (`over_refusal_runs/refused16_questions.json`).
- One run per configuration: planner noise of about 1–2 items is expected.

## Steps and results

| # | change | where | result |
|---|---|---|---|
| 0 | baseline: old prompt, vector retrieval (MS4) | — | 16 items: 8 refused, behaviour acc 25% (MS3 had 16 refused with keyword retrieval) |
| 1 | prompt v1: answer from retrieved release notes / README; partial when a related signal exists; refuse only if neither SQL nor context can answer | `prompts.py` PLAN | 16 items: 7 refused, acc 31% |
| 2 | diagnosis of the 7 left | — | 5 = retrieval missed the evidence (Hit@5 = 0: Polars 2.0, Meilisearch, vLLM 0.32, Gitea 28.x, OpenRA); 2 = planner (kcc_276 named a closer signal yet refused; kcc_394 had the READMEs but not their licence section) |
| 3 | prompt v2: naming a closer signal means partial, not refuse; context answering one of several asks means partial | `prompts.py` PLAN | (measured together with 4) |
| 4 | retrieval: question naming a tracked repo is also searched with rag-api's `repo_name` filter (RRF merge); release of the version the question names ranked first | `retrieval.py` HttpRetriever | retrieval on 131 benchmark questions: Hit@5 0.649 → 0.756, Recall@5 0.541 → 0.649, MRR 0.541 → 0.610; 14 questions newly found, 0 lost (filter alone 0.710, + version 0.756). 16 items: 3 refused, acc 50%, release-content rubric coverage 9% → 23%. Cost: mean retrieval latency ~0.8 s → ~1.3 s |
| 5 | chunk level: a version-matched release also brings its "Breaking changes" section and its start; a licence question searches each named repo's README licence passage | `retrieval.py` HttpRetriever | retrieval on 131: Hit@5 0.756 (unchanged; the change adds text inside documents already found), MRR 0.600. 16 items: **0 refused**, acc 75% (12/16), release-content rubric coverage 23% → 30%; kcc_394 and kcc_412 → answer, kcc_178 → partial. Caveat: the prompt/guardrail edits of steps 6–7 were saved while this run was starting, so it may include them; the 85-item run is the clean measurement |
| 6 | prompt: when the data has a standard definition ("is it active/maintained?" = recent releases and pushes), answer, not partial | `prompts.py` PLAN | measured only together with the other steps (85-item run below); kcc_362 stayed `partial` in the 16-item run |
| 7 | guardrail: a refusal while the context holds documents of a project the question names is asked once more (`RECHECK`) | `workflow.py`, `prompts.py` | measured only together with the other steps (85-item run below) |
| 8 | over-refusal rate is a fixed metric of `agent evaluate` (`report["over_refusal"]`, printed) | `evaluate.py` | — |

## Full test split with every change (steps 1–8), 2026-12-01

`over_refusal_runs/85_test_split_all_changes.json`. The run stopped after 76 of 85 questions: Gemini returned
`403 CONSUMER_SUSPENDED` for the project (project number 122036269617). Compared with the MS3 deployed run on
the 73 items that ran cleanly in both (MS3 used keyword retrieval, so this includes the MS4 retrieval change):

| | MS3 deployed | all changes |
|---|---|---|
| behaviour, strict | 38/73 = 52% | 53/73 = 73% |
| behaviour, lenient | 41/73 | 60/73 |
| over-refusal (answerable refused) | 16/52 = 31% | **0/52 = 0%** |
| expected refuse -> refused | 8/10 | 4/10 |
| expected clarify -> clarify | 5/11 | 4/11 |
| rubric coverage, 40 items both answered | 0.251 | 0.384 |

Side effect: 6 of 10 refuse items are now answered, 5 of them as `partial` (kcc_252, 260, 317, 332, 408) and 1
as `answer` (kcc_268). All six state what the data cannot tell, and the judge found no red flag in any of them.
- kcc_252: the audit already says its label should be `partial`.
- The others ask for one number or a forecast the data lacks (CVE count, star forecast, community).
  The audit's rule for these is `refuse`. The prompt's "name a closer signal -> partial" rule is too loose here.
Not fixed yet.

## State when evaluation stopped

- Gemini access on the project is suspended, so no further runs. The 9 test items not run: kcc_467, 470, 471,
  475, 480, 486, 489, 492, 494.
- Code (not committed): `prompts.py`, `retrieval.py`, `workflow.py`, `evaluate.py`; tests in
  `test_workflow.py`, `test_eval_circuit.py` and the new `test_repo_retrieval.py`. 311 agent tests pass
  (coverage 96%), ruff passes.
- Not measured separately: steps 6 and 7. Not done: tightening the prompt for refuse items, re-measuring the
  side effect.
