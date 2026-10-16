# How the corpus decides what to fetch, how often, and how

## 0. What the unit is: hot projects in an area, not components for a task

The product answers "I want to do X - what is hot right now, is it still alive, is it worth following",
not "which library do I use for a fixed task". A first version tracked 169 hand-picked *component libraries*
in 14 narrow domains (astropy, xarray, …). Measured on 2026-10-16, 98 of the 169 had gained fewer than 30
stars in 30 days and only 11 more than 500: stable infrastructure, nothing to "follow". So the unit became
the **area** (what the user wants to do, 58 of them, named by people) and membership became **automatic by
30-day star velocity**, refreshed daily, with a 365-day memory. That is what every trending system does
(section 1) and it is the only way the list can keep up with what is hot.

Research notes behind `scheduler.py`, `discover.py` and the sources (2026-10-16). Three questions,
each answered from the literature and from well-known systems, then checked against our own data.

## 1. Direction: which repos to add

**What others do**

| system | discovery / ranking signal | inclusion |
|---|---|---|
| GitHub Trending | undisclosed blend of stars, forks, commits, views over a window | automatic, opaque |
| OSS Insight trending | star velocity + activity events over 24 h / 7 d / 30 d (GH Archive) | automatic; its *collections* are hand-curated YAML via PR |
| GitHub Explore | community PRs, qualitative review | human-gated |
| Best of JS / Rising Stars | team picks + public suggestions; rank = stars gained in 12 months | human-gated, then automatic ranking |
| Libraries.io, ecosyste.ms, deps.dev | everything on a package registry | automatic, registry-anchored |

**Rules we adopted**

1. Candidate = shares ≥ 2 topics with the domain's seed repos (topics held by ≥ 2 seeds, generic ones removed) — RepoPal (SANER 2017) and GitHub's repo-topix both use topics + README similarity; a single shared topic is too noisy (LEGION 2024).
2. Rank by stars gained in the last 30 days, require a push in the last 90 days — every automatic system ranks on windowed stars; Borges & Valente show short star histories predict rank well.
3. Flag bursts: ≥ 50 stars in 30 days with > 50 % on one day — StarScout (ICSE '26) found 4.5 M suspected fake stars; AI/LLM repos 16.6 % and tutorial/demo repos 12.1 % of fake-star repos.
4. Record whether the repo is on a package registry (deps.dev) — only 1.23 % of fake-star repos ever were; also filters awesome-lists and tutorials cheaply.
5. Membership is automatic (daily), because tracking what is hot cannot wait for a person; the human decision moved up one level to the area list. Two filters the first live runs showed were needed: the candidate's language must be one the domain's seeds use (rust-database means Rust; this alone removed supabase, metabase, UniGetUI), and educational repos are excluded by words in the name or description (course, book, handbook, from-scratch, days-of, paper …) because deps.dev also "knows" course repos, so the registry signal alone did not stop them.
6. Humans name areas and seeds; the program fills them. `domains.yaml` also defines what the agent may answer about, so nothing is added automatically.

Sources: github.blog/news-insights/company-news/explore-what-is-trending-on-github · ossinsight.io/blog/introducing-trending-page · github.com/github/explore · bestofjs.org/about · docs.libraries.io/overview · docs.deps.dev/faq · arxiv.org/abs/2412.13459 (StarScout) · ink.library.smu.edu.sg/sis_research/3615 (RepoPal) · arxiv.org/abs/1607.04342

## 2. Frequency: how often to re-check

**Literature** (Cho & Garcia-Molina 2000/2003; Olston & Najork 2010)

- Items change as Poisson processes with rate λ. Checking every I: freshness F = (1 − e^(−λI)) / (λI). At I = 1/λ, F ≈ 0.63; at I = 0.25/λ, F ≈ 0.88.
- Under a fixed budget, **uniform re-checking beats proportional-to-change-rate** for any distribution of rates; the optimum is closer to uniform and gives up on items that change faster than the budget allows.
- Estimating λ from "changed / not changed" observations: the naive X/T is biased unless you check ~5× faster than the item changes; use λ̂ = −ln((n − X + 0.5)/(n + 0.5)) / I. When change timestamps are known, count/time is fine.
- Practitioners: feed readers halve the interval on change and double it otherwise; GitHub says poll on a fixed schedule with ETags; ecosyste.ms skips repos synced < 1 week ago; Renovate re-checks a 30-day window for edited releases.

**Our data** (159 repos, 2 years): median gap between releases 28 days; p10 5 days, p90 111 days; CS domains ~10 days, science domains 50–80 days; 28 repos released nothing in 2 years. HN threads (45 with ≥ 5 comments): 59 % of comments in 6 h, 93 % in 24 h, 98 % in 48 h, 100 % in 7 days. READMEs change far less than code (3.6 % of commits touch them, IPSJ 2021).

**Rules we adopted**

- Releases: history is complete, so compute, do not estimate. interval = 0.25 / rate, rate = (releases in last 365 d + 1) / (365 + 30) per day, clamped to [6 h, 30 d]. A new tag seen in the GraphQL state check triggers a fetch at once.
- README: fetch when the default-branch commit moved, else a weekly safety pass; the request is conditional so a push that did not touch the README costs nothing.
- HN threads: age-scheduled, not rate-estimated. Every run for 2 days, daily until 7 days, then frozen. Discovery search per repo daily (hot/warm), every 3 days (cold), weekly (archived).

Sources: oak.cs.ucla.edu/~cho/papers/cho-tods03.pdf · oak.cs.ucla.edu/~cho/papers/cho-freq.pdf · infolab.stanford.edu/~olston/publications/crawling_survey.pdf · docs.github.com/en/rest/using-the-rest-api/best-practices-for-using-the-rest-api · docs.renovatebot.com/key-concepts/scheduling · conf.researchr.org/details/msr-2023/msr-2023-mining-challenge/4 · ipsj.ixsq.nii.ac.jp/records/210665

## 3. Method: cheapest reliable change detection

| source | mechanism | cost | caveat |
|---|---|---|---|
| repo state | GraphQL, 100 aliased repositories per query | ~1 point + topics connection | no 304, but 170 repos ≈ 4 points per run |
| REST `/repos/{r}` | ETag | — | **useless as a change signal**: star/issue counters churn the ETag, so active repos never 304 |
| README | `GET /readme` + If-None-Match | 304 free (authenticated) | ETag undocumented; response embeds blob sha, so it tracks content |
| releases | `GET /releases?per_page=50` page 1 + ETag | 304 free | `/releases/latest` sorts by commit date, not publish date — do not use it |
| HN discovery | Algolia search by URL and by title, `created_at_i >` cursor | free, ~10 k/h (third-party figure) | index lag undocumented; hn-search repo archived 2026-02 |
| HN thread state | Firebase `/v0/item/{id}` → score, descendants | free, **no rate limit** (official) | tree needs N requests, so use Algolia `items/{id}` for the tree once a change is seen |
| star velocity | `GET /repos/{r}/stargazers/history` (weekly buckets with per-day counts) | 1 point | newer endpoint; fall back to nothing if it 404s |
| events API / GH Archive / Atom feeds | — | — | 30 s–6 h latency and 300-event cap; firehose download; undocumented quota — not used |

Sources: docs.github.com/en/graphql/overview/rate-limits-and-node-limits-for-the-graphql-api · docs.github.com/en/rest/releases/releases · github.com/HackerNews/API · nedbatchelder.com/blog/201412/rest_api_gotcha_and_webhookdb · raw.githubusercontent.com/renovatebot/renovate/main/lib/util/github/graphql/readme.md

## Budget check

~170 repos: state check 2 GraphQL queries (~4 points); README and releases only when a signal moved (304 = free); HN search 170 free requests; Firebase pre-checks free. A quiet run costs under 10 points; a busy day under 200. Discovery (weekly): ~40 searches + ~2 calls per candidate ≈ 400 points.
