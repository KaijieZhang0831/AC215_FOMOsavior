# training

Fine-tunes Gemini on Vertex AI for the agent's answer step (writing the answer from the query result),
evaluates it, and tracks every run in Weights & Biases. Run from the repo root:

```bash
uv sync --project src/training --group dev
uv run --project src/training python -m training split    # freeze train/validation/test -> benchmark/splits/split_v1.json
uv run --project src/training python -m training evidence --snapshot <dir>   # once: evidence results -> benchmark/query_results/
uv run --project src/training python -m training build    # Vertex tuning files -> data/training/ (git-ignored)
uv run --project src/training python -m training tune --dry-run   # check config, W&B offline, no GCP calls
uv run --project src/training python -m training tune             # upload, start the job, wait, log to W&B
uv run --project src/training python -m training curves --job <id> --wandb-run <run>   # copy a job's loss curves into a W&B run
uv run --project src/training python -m training evaluate --answer-model <endpoint> --answer-location us
uv run --project src/training --group pipeline python -m training pipeline compile   # Vertex AI pipeline spec
uv run --project src/training --group dev --group pipeline pytest -q src/training/tests
```

In Docker: `docker compose run --rm training <command>` (image: [`Dockerfile`](Dockerfile), built from the repo
root because it also holds `src/agent` and `benchmark/`). For tuning and evaluation it needs your ADC
(`docker-compose.adc.example.yml`), `GCP_PROJECT` and `WANDB_API_KEY` in `.env`.

## What is tuned

The agent's workflow (src/agent) makes two kinds of Gemini calls: **plan** (behaviour + SQL, checked by sqlguard,
retried once) and **answer** (turn the rows into a short answer). Only the answer step is tuned: the SQL has a
verifier (gold results) and works well on `gemini-3.8-flash`, while answer quality (stating the definition and
window, not over-claiming, clarifying or refusing in the right tone) is what the reviewed reference answers
teach. So the tuned model replaces the answer step only: the agent reads `LLM_ANSWER_MODEL` (the tuned
endpoint) and `GCP_ANSWER_LOCATION` (its location, `us`); with them unset nothing changes. Method: Vertex
supervised tuning with a LoRA adapter (`--adapter-size`) on `gemini-3.5-flash`. A tuned endpoint answers with
thinking level MINIMAL, as Vertex recommends for tuned Gemini 3 models, since tuning teaches the answer directly.

## Split (`training/split.py`)

The benchmark is both what we tune on and what we report, so each question is assigned once:

| set | rule | count (split_v1) |
|---|---|---|
| test | the team's hand-made sets (`questions_ms2*.json`, `questions_monica_rag.json`), always; plus 20 % of the agent-written sets | 197 (23 multi-turn) |
| validation | 10 % of the agent-written sets (`questions_ms3.json`, `questions_ms3_multiturn.json`) | 67 (16 multi-turn) |
| train | 70 % of the agent-written sets | 475 (111 multi-turn) |

The agent-written set is split by **group**, not by question: questions about the same project (or, without
one, the same area), read from the literals in their evidence SQL (for a conversation, the SQL of all its
turns), go to the same split. Adding the multi-turn set on 2026-11-12 moved none of the 589 earlier items. A question about
project X in train would otherwise give away the answer to another question about X in test. The split
comes from `sha256(salt + group)` with a fixed salt, so it is reproducible and cannot be adjusted after
seeing scores; the tests fail if the committed file and a fresh run disagree. Report scores on the test
split: `python -m agent evaluate --bench ... --split test`.

## Tuning files (`training/build_sft.py`)

Each example is one answer-step call of the agent, exactly as the agent makes it, in Vertex AI's supervised
tuning JSONL (no system instruction, because the agent sends none):

```json
{"contents": [{"role": "user", "parts": [{"text": "TASK: answer\nWrite the final answer ...\nQuestion: ...\nDefinition used: ...\nSQL: ...\nResult (20 rows), columns: ...\n- repo_name=..., stars_30d=958\n..."}]},
              {"role": "model", "parts": [{"text": "{\"answer\": \"<reviewed reference answer>\"}"}]}]}
```

The user turn is `agent.prompts.answer`: the question; the item's definitions and window as the definition;
the item's evidence SQL and its result rows (the first 30, as the agent shows them; several queries are numbered
in one block); the evidence documents and document queries as context; for partial items the note to say what
the data cannot tell. The model turn is the JSON the agent parses. The results come from
`benchmark/query_results/ms3_query_results.json` (`python -m training evidence`, `training/evidence.py`): every
evidence query re-run on the frozen snapshot (data version fa1124059b1db141) and checked against the
benchmark's `evidence_result_sha`, so `build` needs neither the snapshot nor GCP.

| source | used | left out |
|---|---|---|
| `questions_ms3.json` (500, single-turn) | 271 train + 38 validation | 85 test split; 91 clarify / refuse (decided by the plan step, they never reach the answer step); 12 with a key fact missing from the prompt (beyond the rows shown); 3 whose result no longer matches the benchmark's hash |
| `questions_ms3_multiturn.json` (150 conversations) | 82 train + 12 validation | 23 test split; 33 clarify / refuse |
| `benchmark/qa_finetune.jsonl` (63) | 0 | all: a different prompt (system prompt + `Data:` list of facts) from what the agent sends, and 61 are test questions |
| `sft_trajectories_v1.jsonl` (30, AC215 workspace, `--trajectories`) | 19 to `fc_train.jsonl` | 11: test split |

**Single-turn and multi-turn.** Users ask both standalone questions and follow-ups ("and for Rust?", "is the
second one still maintained?", "no, I meant releases"), so the tuning data has both, as is usual for chat
tuning. A follow-up example is the same answer-step call with the session's earlier turns in a "Conversation
so far" block (`agent.prompts.history_block`), which the agent sends whenever a session has history; a
single-turn prompt has no such block and is byte-for-byte what it was before. The multi-turn items
(`benchmark/questions/questions_ms3_multiturn.json`, written to `eval/benchmark/ms3_cc/BRIEF_MT.md` in the
AC215 workspace: nine follow-up patterns, every number in every turn checked against the snapshot) give 94 of
the 403 train + validation examples. Most single-turn items already need several queries (314 of the 387
answer/partial items have two or more), so multi-step answers were covered before.

Run `python -m training evidence --bench benchmark/questions/questions_ms3_multiturn.json --snapshot DIR` for
the multi-turn results file. Use DuckDB 1.5 (the version the benchmark was written with): DuckDB 2.0 names an
unaliased `x::DATE` column differently, so a few result hashes would not match and those items would be left out.

An example is left out when one of its key facts is not in the prompt: tuning on it would teach the model to
state numbers it was not given, against the prompt's own rule. Known gap: some reference answers describe a
project in a few words ("a tool for running large models on your own desktop") that the result rows do not
contain; the prompt allows that only when the result or context says it. The v1 trajectories are tool-calling
conversations for an earlier agent design (tools the current agent does not have), so they are written in
function-calling form to a separate file and not tuned on by default. `manifest.json` lists counts per
source and split, everything left out with the reason, and the sha256 of each file.

## Tuning job and W&B (`training/tune.py`)

Base model `gemini-3.5-flash` (`--base-model`). The agent runs gemini-3.8-flash, which Vertex cannot tune.
Of the models Vertex can tune (3.5 Flash, 3.5 Flash-Lite, 3.1 Flash-Lite; the 2.5 models retired on
2026-10-20), 3.5 Flash is the strongest, so the tuned model has a fair chance against the deployed 3.8 Flash; it
is supported until May 2027 or later, and it also supports reinforcement learning fine-tuning and tuning
checkpoints. Preference tuning was only offered for the retired 2.5 models, so a later run would use
reinforcement learning fine-tuning with our own checks (behaviour, gold results) as rewards. Tuning costs
$0.01 per 1,000 training tokens: about 0.43 M tokens per epoch here, so roughly $13 for 3 epochs. Defaults:
3 epochs, learning-rate multiplier 1.0, adapter size 4, location `us` (the multi-region where Vertex tunes and
serves 3.5 Flash).

W&B project `$WANDB_PROJECT` (default `fomosavior`), `job_type` train. The config holds the hyperparameters,
the split version, the data file hashes, and the training image with its tag, so every run names the code
that produced it. The data files are logged as a dataset artifact. While the job runs, the step records the
job state every minute and reads Vertex's curves (training and validation loss, token accuracy, number of
predictions) where Vertex keeps them: the TensorBoard behind the job's `experiment` for Gemini 2.5 and earlier,
or, for `gemini-3.5-flash`, the `metrics.json` file at the job's `gcs_metrics_uri`, which Vertex writes when the
job ends (one JSON line per step and metric). After the job ends the step keeps reading once a minute for up to
10 minutes so late values are not lost. The two series use their own x-axes (`job/minute` and `vertex/step`),
so neither drops the other's points. It also logs perplexity, epoch and the best validation loss, and at the end
the tuned model and endpoint and Vertex's `tuning_data_stats`. The endpoint (`--endpoint-out`, which the next
pipeline step evaluates) and the full run record are written before anything that talks to W&B, so a W&B error
cannot lose them. The record (the config, the job as Vertex returned it at the start and at the end, every
state change with its time, and a summary of the curves) is saved as `tuning_record.json` in the run's log
folder, next to the tuning files in `gs://fomosavior-dvc-508704/training/<run>/`, and as a W&B artifact (type
`tuning-record`); the raw `metrics.json` is kept there too. The record in the bucket stays even without W&B.
`python -m training curves --job <id> --wandb-run <run>` copies a finished job's curves into an existing run. The evaluation runs (`agent evaluate --wandb`,
`job_type` eval) go to the same project, so base and tuned models can be compared on the test split.

## Evaluation (`training/evaluate.py`)

`python -m training evaluate [--answer-model M --answer-location R]` copies the frozen snapshot the agent-written
benchmark was checked on (`data_version` fa1124059b1db141, from `gs://fomosavior-dvc-508704/serving/`) to
`data/eval_snapshot/`, then runs `agent evaluate --agent workflow --split test --judge --wandb` with M writing the
answers. Behaviour and SQL do not depend on the answer model; the answer text does, and only the rubric judge
(coverage of the must-address points, red flags) grades it. Three answer models are compared:

| run | `--answer-model` | question it answers |
|---|---|---|
| deployed | (empty: `LLM_MODEL`, gemini-3.8-flash) | what production does today |
| base | `gemini-3.5-flash` | the starting point of tuning |
| tuned | the tuned endpoint | what tuning changed (vs base) and whether it beats production (vs deployed) |

## Vertex AI pipeline (`training/pipeline.py`)

```
build_data ─► tune ─► evaluate tuned
evaluate deployed        (no dependency: runs while the tuning job runs)
evaluate base            (same)
```

Kubeflow Pipelines v2, one container component per step, all on the training image; each step is the CLI
command above, so a step that fails on Vertex can be rerun locally the same way. Parameters: `base_model`,
`epochs`, `lr_multiplier`, `adapter_size`, `tuning_location`. The tune step is never served from the pipeline
cache. Outputs (tuning files, tuned endpoint, evaluation reports) are pipeline artifacts under
`gs://fomosavior-dvc-508704/pipeline-root`; scores and curves are in W&B.

```bash
scripts/run_pipeline.sh setup    # once: service account fomo-pipeline (Vertex AI user, bucket writer,
                                 # secret reader) and $WANDB_API_KEY stored as secret wandb-api-key
scripts/run_pipeline.sh build    # Cloud Build -> us-east1-docker.pkg.dev/<project>/fomo/training:<commit>
scripts/run_pipeline.sh run      # compile for that image and submit; prints the console link
```

The W&B key reaches the steps by secret name only (`WANDB_API_KEY_SECRET`, `training/credentials.py`), never as
a pipeline parameter, which the console would show.

Credentials: Application Default Credentials for GCS and Vertex AI, `WANDB_API_KEY` for W&B; none in the repo.

Since Milestone 5 the pipeline ends in the promotion gate: a `gate` step runs
`python -m training.retrain decide --exit-zero` on the deployed and the tuned reports of the run and writes its
`decision` artifact (promote or keep, and the model setting to apply). It deploys nothing; a person applies a
promote decision. One run is one paired comparison and the gate asks for two, so a single run's decision is keep.
The whole pipeline was compiled, its first step run and the gate run on existing reports offline on 2026-12-15,
with no model call: [`pipeline_rehearsal.txt`](../../docs/ms5_evidence/pipeline_rehearsal.txt).

## Retraining check, deployment decision and the demand report (Milestone 5)

The commands below are offline: they read local files, call no model and change no deployment. Run them from the
repository root with [uv](https://docs.astral.sh/uv/) installed, and set `FOMO_LLM=fake` first, so that no
command can reach a real model by accident (the `.env` file may select Vertex AI).

```bash
export FOMO_LLM=fake
```

### Is retraining due?

The tuning data is built from the train and validation questions, their evidence results on
the frozen snapshot and the agent's answer prompt. `check` rebuilds those files in a temporary folder and compares
their sha256 with the files of the last tuning run, recorded in
[`benchmark/evaluation/last_tuning.json`](../../benchmark/evaluation/last_tuning.json):

```bash
uv run --project src/training python -m training.retrain check          # add --json for a machine-readable answer
```

Exit code 0: up to date. 10: retraining is due; it prints which files changed and the plan (build the image, run
the pipeline, run the gate, deploy on a pass, update the record). 2: no record to compare with. On `main` it has
answered 10 since commit `0d1a0ff` changed the content filter and the answer prompt after run 2
([evidence](../../docs/ms5_evidence/local_retrain.txt)); later changes to the prompt changed the training file again
(on 2026-12-15 its sha256 began `1f61234b`). It starts nothing; a person authorised by the team runs the plan.

### May a new model be deployed?

`decide` runs the promotion gate
([criteria and thresholds](../../benchmark/evaluation/promotion_gate.md)) on paired evaluation reports, one pair per
run, and writes the decision:

```bash
uv run --project src/training python -m training.retrain decide \
  --champion <deployed report, run 1> --challenger <tuned report, run 1> \
  --champion <deployed report, run 2> --challenger <tuned report, run 2> \
  --endpoint <tuned endpoint> --out decision.json
```

Exit code 0: promote; `decision.json` names the tuned endpoint as the answer model (`LLM_ANSWER_MODEL`). Exit
code 1: keep the deployed model and change nothing. On the reports of Milestone 3 it says keep, and GKE serves the
untuned `gemini-3.8-flash`. A person applies a decision to the cluster ([how](../../docs/deployment.md#7-which-model-answers)).

### Demand logging and feedback (off by default)

With `FOMO_DEMAND_LOG=1` on `agent-api`, each `/ask` log line
also holds a few keywords, the repos named, the areas the SQL filtered on and the posts the answer cited (never
the question itself), and `POST /feedback` records whether an answer helped and an optional comment. Without it,
`/feedback` answers `{"ok": true, "recorded": false}` and records nothing. `GET /health` reports the setting as
`demand_log`. No manifest in `k8s/` sets it, so the cluster runs with it off. What is recorded and why:
[design](../../docs/design.md#demand-feedback-loop-milestone-5-designed-partly-built).

### Rebuild the trends page and the Domains list

From an exported `/ask` log, or a simulated one, with a metrics
snapshot and the pipeline's `hot.json` for the repo lists:

```bash
uv run --project src/training python -m training.demand sample sample.jsonl     # a simulated log ("sample": true)
uv run --project src/training python -m training.demand report sample.jsonl --since 7d   # the developers' report
uv run --project src/training python -m training.demand report sample.jsonl \
  --db fomo.duckdb --hot hot.json --projection --html src/frontend/public/trends.html
uv run --project src/training python -m training.domains --db fomo.duckdb --out src/frontend/src/domains.json
```

The page and the list are files built into the frontend image, so they change when these run again and the
frontend is deployed.

### Known issues and limitations

- Retraining is detected, not triggered: no CI/CD workflow runs `check` or starts training, by the team's rules
  after the project's suspension. Training and evaluation (items 8 to 10 of the
  [requirements](../../docs/ms5_evidence/requirements.md)) rest on the runs of Milestone 3; no model was trained or
  evaluated again in Milestone 5.
- The gate writes a decision; it is not connected to an automatic deployment step.
- The gate's coverage comes from an LLM judge whose agreement with a person has not been measured.
- Criterion 2 (behaviour) needs about 350 paired items for a fair test at a 5-point margin; two runs of the full
  test split reach that, one run of the 85 rubric questions does not
  ([why](../../benchmark/evaluation/promotion_gate.md#what-the-bar-implies-for-the-next-run)).
- The trends page runs on simulated questions and says so; the repo lists on it are real data. Its projection has
  been checked only on simulated questions.
- Demand logging has not run on real traffic, and keywords and feedback comments are words users typed: turning
  it on is a team decision.
