# Promotion gate: when may a new answer model replace the deployed one?

Yixuan Xin, 2026-12-01. Code: [`src/training/training/gate.py`](../../src/training/training/gate.py)
(`python -m training.gate`), tests: [`src/training/tests/test_gate.py`](../../src/training/tests/test_gate.py).

**Why.** A lower training loss says the model imitates the reference answers more closely; it does not say the
agent answers new questions better. Before a challenger (for example a fine-tuned answer model) replaces the
champion (the deployed answer model), it has to clear a bar on the held-out test split that is **fixed before
the result is seen**, so the bar cannot be moved to fit a result.

## Status at Milestone 5

- **Which model serves.** GKE answers with the **real Gemini base model**, `gemini-3.8-flash` on Vertex AI: the
  untuned champion of runs 1 and 2. No `LLM_ANSWER_MODEL` is set, so no tuned model answers. (The cluster
  answered with the offline fake LLM until it was switched for the showcase; the evidence files of 2026-12-12
  are from before the switch.)
- **The decision to keep the base model is unchanged.** Neither run's challenger clears criterion 1, and the
  Milestone 5 change to criterion 2 (below) cannot change that: criterion 1 fails in both runs on its own.
- **Retraining is offline change detection, not an automatic trigger.** `python -m training.retrain check` tells
  a person whether the tuning data has changed since the last tuning run and prints the plan. No CI/CD workflow
  runs it, and nothing it does starts a pipeline, a tuning job or an evaluation.
- **The gate produces a decision; it does not deploy.** `python -m training.retrain decide` writes
  `decision.json` (promote or keep, and the model setting to apply). It is not connected to the deployment:
  switching the answer model stays a separate, deliberate step by a person (`LLM_ANSWER_MODEL` on the cluster).
- **What changed in the criteria in Milestone 5.** Criterion 2 (behaviour not worse) used to be checked in each
  run on its own; it is now decided once on the paired items of all runs **pooled**, with the same margin
  (−0.05) and the same one-sided 95% bound. Criteria 1, 3 and 4 must still hold in every run, and criterion 5
  still asks for at least two runs. The reason is under "What the bar implies for the next run".

## The bar

Every comparison is **paired**: champion and challenger come from the same pipeline run, on the same test
questions, with the same planner, data version and judge; only the answer model differs. Items where either side
had an agent error or a failed judge call are left out of both.

| # | criterion | test | why this number |
|---|---|---|---|
| 1 | better answers | rubric coverage, paired over the items both answered: **95% CI lower bound of (challenger − champion) > 0** | the point of a new answer model is better answers; a positive mean with a CI that includes 0 is not evidence |
| 2 | behaviour not worse | behaviour accuracy, paired over all valid items **of all runs together**: **one-sided 95% lower bound of the difference > −0.05** (non-inferiority) | the answer model should not change behaviour at all (the planner chooses it), so a real drop means something else changed. 5 points, not 3: a 3-point margin would reject almost any challenger on sample size alone (see below) |
| 3 | no more red flags | share of answers with at least one red flag, same items as 1: **challenger ≤ champion** | a model that covers more points by also making more listed mistakes is not better |
| 4 | valid run | **agent errors + judge failures < 5%** of the items in each report; otherwise the run does not count and is rerun | runs interrupted by quota or a `403` measure the outage, not the model |
| 5 | replicated | **criteria 1, 3 and 4 hold in each of at least 2 paired runs**; criterion 2 is decided on those runs pooled | the planner changes its behaviour on about 14% of items between identical runs, so one run can pass by chance |

Promote only if all five hold. Bounds come from a paired bootstrap (10,000 resamples, fixed seed), so the same
reports always give the same decision. Switching the answer model is one setting on the running service
(`LLM_ANSWER_MODEL`, see "Champion and challenger" in the
[project history](../../docs/project-history.md#2-model-performance-are-the-answers-still-good)); removing it
switches back.

## Applied to the runs we have

**Run 1** (2026-11-11, project `fomo-ivy`, [`benchmark/evaluation/`](README.md)): champion deployed, challenger
untuned base. The tuned model's evaluation in this run returned `403` on every item, so it cannot be gated.

```bash
python -m training.gate --champion benchmark/evaluation/report_deployed.json \
                        --challenger benchmark/evaluation/report_base.json --name run1
```

| criterion | run 1: base vs deployed |
|---|---|
| 1 better answers | **fail**: −0.063 [−0.115, −0.012] (34 items both answered) |
| 2 behaviour not worse | pass: +0.015, lower bound −0.046 (65 paired items) |
| 3 red flags not higher | **fail**: 29% → 44% |
| 4 valid run | **fail**: 15% / 24% of items failed (Gemini `403`) |
| 5 replicated | **fail**: one run |
| **decision** | **keep the deployed model** |

**Run 2** (2026-11-12, team project, [project history, "Run 2"](../../docs/project-history.md#run-2-2026-11-12-team-project-ac215-508704)):
champion deployed, challenger tuned. The per-item reports are in the team bucket's pipeline artifacts; the paired
numbers below are the ones the README published at the time (now in the project history).

| criterion | run 2: tuned vs deployed |
|---|---|
| 1 better answers | **fail**: −0.028 [−0.060, +0.003] (n = 81); against the untuned base −0.041 [−0.073, −0.010] |
| 2 behaviour not worse | 0.482 vs 0.494 (−0.012); its lower bound needs the per-item reports |
| 3 red flags not higher | 12 → 11 red flags over all 85 items; the paired share needs the per-item reports |
| 4 valid run | pass: 2 timeouts each (2%) |
| 5 replicated | **fail**: one run |
| **decision** | **keep the deployed model** |

Criterion 1 alone decides both runs: when the mean difference is below 0, the lower bound is too. This matches
what the team concluded by reading the results; the gate makes that a rule written down before the next run.

## What the bar implies for the next run

- **Criterion 2 needs more items, even at 5 points.** Behaviour is chosen by the planner, which changes its
  choice on about 14% of items between identical runs. With no real difference, the per-item differences then
  have a variance of about 0.14, and the one-sided 95% lower bound sits near −1.645 × √(0.14 / n): about −0.076
  at n = 65, −0.067 at n = 85, −0.047 at n = 174 and −0.033 at n = 348. So with today's 85 rubric questions even a
  5-point margin rejects most challengers that behave the same as the champion; a 3-point margin would need
  about 420 items. We set 5 points now, before the next run, and score the full test split (174 questions: the
  85 rubric items plus the 89 hand-made gold-SQL items, whose behaviour is scored without a judge). Pooling the
  two required runs (criterion 5) doubles n again, to about 350, where 5 points is a fair test. **Since
  Milestone 5 the gate pools them**: criterion 2 is computed over the paired items of every run given
  (`pooled_behaviour()` in `gate.py`), while criteria 1, 3 and 4 must still hold in each run.
- **Criterion 5 means the pipeline should evaluate twice** (two evaluation steps per model, or two runs).
- **Run the gate on the full reports of run 2** (`python -m training.gate --champion <deployed report> --challenger
  <tuned report>`) to fill in criteria 2 and 3; the decision cannot change, because criterion 1 already fails.
- **The judge is part of the bar.** Coverage comes from an LLM judge whose agreement with a person is not yet
  measured (README, Monitoring). A hand-graded sample would show whether a 0.03–0.06 coverage difference is
  larger than the judge's own noise.

## Automated retraining and the deployment decision (Milestone 5)

Code: [`src/training/training/retrain.py`](../../src/training/training/retrain.py) (`python -m training.retrain`),
tests: [`src/training/tests/test_retrain.py`](../../src/training/tests/test_retrain.py), evidence:
[`docs/ms5_evidence/local_retrain.txt`](../../docs/ms5_evidence/local_retrain.txt).

**When is retraining due?** The tuning data is not the daily corpus. It is built from the train and validation
questions, their evidence results on the frozen snapshot, and the agent's answer prompt
(`python -m training build`, the pipeline's first step). New or changed questions, new evidence results, a new
data version or a changed answer prompt all change the files it writes. So the trigger compares one thing, the
sha256 of each tuning file, with the files the last tuning run used, recorded in
[`last_tuning.json`](last_tuning.json):

```bash
python -m training.retrain check     # offline; exit 0 = up to date, 10 = retraining is due (prints the plan), 2 = no record
```

It rebuilds the files in a temporary folder and starts nothing: no model call, no pipeline, no tuning job, no
cloud access. The plan it prints (build the image, run the pipeline, gate, deploy on a pass, update the record)
is for a person authorised to run it; no workflow runs it, because the team's Milestone 5 rules allow no live
training or evaluation in CI/CD.

**What it found on 2026-12-13.** Retraining is due. The record's train file hash is reproducible: the same build
on commit `e04eebb`, the image of run 2, gives `72c0da6c…`, the hash in that run's name. Today's `main` gives
`17948be8…` with the same 353 examples: commit `0d1a0ff` (2026-11-12, after run 2's image was built) changed the
content filter and how result rows are written into the answer prompt. The deployed agent's answer prompt is no
longer the one the tuned model was trained on.

**Which model is deployed?** After a new run, the gate decides on its reports:

```bash
python -m training.retrain decide --champion <deployed report> --challenger <tuned report> \
                                  --champion <deployed report 2> --challenger <tuned report 2> \
                                  --endpoint <tuned endpoint> --out decision.json
```

Exit code 0 means promote: `decision.json` names the tuned endpoint as the answer model (`LLM_ANSWER_MODEL`).
Exit code 1 means keep the deployed answer model and change nothing. On the reports we have, the decision is to
keep it, and the cluster does: it serves the untuned base model `gemini-3.8-flash`. Applying a decision to the
cluster's model setting is the deployment's step, done by a person
([`docs/deployment.md`](../../docs/deployment.md#7-which-model-answers)); the gate is not connected to it, and no
workflow applies a decision automatically.

