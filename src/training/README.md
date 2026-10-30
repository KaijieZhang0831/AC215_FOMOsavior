# training

Fine-tunes Gemini on Vertex AI for the agent's answer-writing behaviour (answer, partial answer, clarifying
question, refusal) and tracks every run in Weights & Biases. Three steps, run from the repo root:

```bash
uv sync --project src/training --group dev
uv run --project src/training python -m training split    # freeze train/validation/test -> benchmark/splits/split_v1.json
uv run --project src/training python -m training build    # Vertex tuning files -> data/training/ (git-ignored)
uv run --project src/training python -m training tune --dry-run   # check config, W&B offline, no GCP calls
uv run --project src/training python -m training tune             # upload, start the job, wait, log to W&B
uv run --project src/training --group dev pytest -q src/training/tests
```

## Split (`training/split.py`)

The benchmark is both what we tune on and what we report, so each question is assigned once:

| set | rule | count (split_v1) |
|---|---|---|
| test | the team's hand-made sets (`questions_ms2*.json`, `questions_monica_rag.json`), always; plus 20 % of the agent-written set | 174 |
| validation | 10 % of the agent-written set (`questions_ms3_kaijie_cc.json`) | 51 |
| train | 70 % of the agent-written set | 364 |

The agent-written set is split by **group**, not by question: questions about the same project (or, without
one, the same area), read from the literals in their evidence SQL, go to the same split. A question about
project X in train would otherwise give away the answer to another question about X in test. The split
comes from `sha256(salt + group)` with a fixed salt, so it is reproducible and cannot be adjusted after
seeing scores; the tests fail if the committed file and a fresh run disagree. Report scores on the test
split: `python -m agent evaluate --bench ... --split test`.

## Tuning files (`training/build_sft.py`)

Vertex AI supervised tuning JSONL, one example per line:

```json
{"systemInstruction": {"role": "system", "parts": [{"text": "You are FOMOsavior, ..."}]},
 "contents": [{"role": "user", "parts": [{"text": "<question>\n\nData:\nas_of: ...\nFacts from the metrics database:\n- ..."}]},
              {"role": "model", "parts": [{"text": "<reviewed reference answer>"}]}]}
```

| source | used | left out |
|---|---|---|
| `benchmark/qa_finetune.jsonl` (63) | 2 | 61: they are benchmark questions in the test split |
| `questions_ms3_kaijie_cc.json` (500) | 364 train + 51 validation | 85: test split |
| `sft_trajectories_v1.jsonl` (30, AC215 workspace, `--trajectories`) | 19 to `fc_train.jsonl` | 11: test split |

All sources share qa_finetune's system prompt. A benchmark item becomes the question plus a `Data:` section
built from its verified key facts, window and definitions, and its reviewed reference answer; clarify items
have no `Data:` section, which is how the prompt tells the model to ask. The v1 trajectories are tool-calling
conversations for an earlier agent design (tools the current agent does not have), so they are written in
function-calling form to a separate file and not tuned on by default. `manifest.json` lists counts per
source and split, everything left out with the reason, and the sha256 of each file.

## Tuning job and W&B (`training/tune.py`)

Base model `gemini-2.5-flash` (`--base-model`): the agent runs gemini-3.8-flash, which Vertex cannot tune,
and 2.5 Flash supports both supervised and preference tuning, so the planned preference (DPO-style) run starts
from the same model. Defaults: 3 epochs, learning-rate multiplier 1.0, adapter size 4, `us-central1`.

W&B project `$WANDB_PROJECT` (default `fomosavior`), `job_type` train: hyperparameters, split version and
file hashes as config; the data files as a dataset artifact; job state while it runs; afterwards the
tuned model and endpoint, Vertex's `tuning_data_stats`, and the metric rows Vertex writes to the job's
`gcs_metrics_uri` (loss curves), one step per row. The evaluation runs (`agent evaluate --wandb`,
`job_type` eval) go to the same project, so base and tuned models can be compared on the test split.

Credentials: Application Default Credentials for GCS and Vertex AI, `WANDB_API_KEY` for W&B; none in the repo.
