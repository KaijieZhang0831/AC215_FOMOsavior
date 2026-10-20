# Agent evidence (MS2)

Runs on 2026-10-19 with Gemini 3.8 Flash on Vertex AI, against a real snapshot collected
that day (14 of 17 tracked repos, unauthenticated collector run; PyPI history from
pypistats). Full outputs, produced by `python -m agent compare`:

- [`compare_plain_gemini_2026-10-19.md`](compare_plain_gemini_2026-10-19.md): agent vs plain
  Gemini (no web access), with the latency per step. Claude and ChatGPT were not run: Claude
  has no quota in the team GCP project yet, and there is no OpenAI key.
- [`compare_gemini_search_2026-10-19.md`](compare_gemini_search_2026-10-19.md): agent vs Gemini
  with Google Search grounding. Vertex AI returned 429/503 during this run, so its timings
  are inflated by retries and are not used below.

## Where the time goes

Mean over six questions, retrieval off (first run):

| Step | Mean | Share |
|---|---:|---:|
| retrieve (src/rag vector search, measured separately on a ~3.3k-chunk index) | ~80 ms warm | <1% |
| schema (database context for the prompt) | 15 ms | <1% |
| plan (1st Gemini call) | 8.5 s (4.4–15.3 s) | ~69% |
| query (SQL) | 5 ms | <1% |
| answer (2nd Gemini call) | 3.8 s | ~31% |
| total | 12.3 s | |

The two LLM calls are almost all of it. Options: lower Gemini's thinking level, a shorter
plan prompt, and a template instead of the second call when the result is a single number.

## What the comparison shows

| Question | Plain Gemini | Gemini + search | Agent |
|---|---|---|---|
| Stars of astral-sh/uv now | can't know (cutoff) | ~90,891 | 90,905, with SQL and as-of time |
| Most PyPI downloads, 30 days | can't know | uv 127.8M, poetry 40.4M, pdm 5.4M, no definition or window | uv 135.2M, poetry 40.8M, pdm 1.3M, without mirrors, 9/19–10/18 |
| Rust DB releases, 30 days | can't know | names SurrealDB v3.3.0 on Sept 29 (not in our data; unverifiable) | "none": wrong, see below |
| PRs merged into uv, 7 days | can't know | failed (503) | "0": wrong, see below |
| Poetry downloads July vs Sept | can't know | "yes, users moved to uv" | refuses: PyPI changed counting on 2026-08-24 |
| Most popular package manager | answers "pip / uv" without a metric | answers "pip" without a metric | asks which metric (one run) or answers by stars with the caveat (another run) |

The Poetry question is the clearest case. In our data both poetry and uv drop about 40% on
2026-08-24 (poetry 2.54M to 1.45M per day, uv 6.88M to 4.13M), the day PyPI stopped counting
metadata requests. A migration from poetry to uv would not make uv drop too; web search found
the numbers but not that they can't be compared.

The agent's two wrong answers are data coverage, not SQL: the GitHub events API returns about
300 recent events per repo, so for active repos it covers only days (uv's PR events are all
from 10-19), and "past N days" ends yesterday, which excluded SurrealDB's five releases on
10-19. The agent reported 0 instead of "not enough data". Next step for the harness: check that
the data covers the requested window before answering.
