# MS3 answer-model comparison

- `deployed`: 85 items, 13 with an agent or judge failure
- `base`: 85 items, 20 with an agent or judge failure

Paired set: **65 items** that ran cleanly in every run (20 dropped: kcc_403, kcc_408, kcc_411, kcc_412, kcc_422, kcc_423, kcc_433, kcc_440, kcc_445, kcc_455, kcc_459, kcc_467, kcc_470, kcc_471, kcc_475, kcc_480, kcc_486, kcc_489, kcc_492, kcc_494).
Expected behaviour in the paired set: {'answer': 33, 'clarify': 10, 'partial': 15, 'refuse': 7}. Audit relabels applied: kcc_252, kcc_265.

## 1. Behaviour accuracy (95% Wilson CI)

| run | strict | lenient (stated definition accepted on clarify) |
|---|---|---|
| deployed | 35/65 = 54% [42%, 65%] | 38/65 = 58% [46%, 70%] |
| base | 36/65 = 55% [43%, 67%] | 39/65 = 60% [48%, 71%] |

Paired deployed vs base: 3 items right only in deployed, 4 only in base; exact McNemar p = 1.00.
The behaviour is chosen by the planner, which is the same model in every run; the answer model cannot change it. The two runs chose the same behaviour on 56/65 items (86%), so differences in this table are **planner run-to-run noise**, not an answer-model effect.

## 2. Where the behaviour goes wrong (first run, paired set)

| expected \ got | answer | partial | clarify | refuse |
|---|---|---|---|---|
| answer | 20 | 8 | 0 | 5 |
| partial | 1 | 4 | 1 | 9 |
| clarify | 1 | 2 | 5 | 2 |
| refuse | 1 | 0 | 0 | 6 |

**Over-refusal:** 14/48 = 29% [18%, 43%] of answerable items (answer/partial) were refused by `deployed`.
`base`: 16/48 = 33% [22%, 47%].

By category: {'what_is': 4, 'release_content': 3, 'unanswerable_partial': 3, 'project_alive': 1, 'buzz_vs_activity': 1, 'unanswerable': 1, 'ambiguous': 1}.

## 3. Answer quality (LLM judge), items every run answered

34 items. Coverage = share of `must_address` points the judge marks as addressed; red flags = `red_flags` items the answer commits.

| run | mean coverage | items with ≥1 red flag |
|---|---|---|
| deployed | 0.24 | 10/34 = 29% [17%, 46%] |
| base | 0.18 | 15/34 = 44% [29%, 61%] |

Paired difference base − deployed: -0.063 (bootstrap 95% CI [-0.115, -0.012]).
base better on 1, worse on 9, tied on 24 items.
Excluding the 8 audit-flagged items (31 left): -0.069 [-0.126, -0.013].

## 4. End-to-end: right behaviour and judged answer

Per item: 0 if the behaviour is wrong; else the judge's coverage (1.0 for a correct clarify/refuse with no must-address points).

| run | mean end-to-end score (all paired items) | answer+partial items only |
|---|---|---|
| deployed | 0.15 | 0.12 (n=48) |
| base | 0.13 | 0.10 (n=48) |

