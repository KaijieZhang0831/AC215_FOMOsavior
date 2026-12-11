# Agent vs plain LLMs (2026-10-19T14:30:35)
Agent: gemini-3.8-flash, retriever none, database data/fomo.duckdb. Plain models get the bare question and today's date (2026-10-19).

## Agent latency per step (ms)

| question | total | retrieve | schema | plan | retry | query | answer |
|---|---:|---:|---:|---:|---:|---:|---:|
| How many GitHub stars does astral-sh/uv have rig | 11118 |  | 17 | 6173 |  | 3 | 4923 |
| Which had the most PyPI downloads in the last 30 | 15093 |  | 14 | 10160 |  | 10 | 4907 |
| Which Rust database projects published a GitHub  | 12918 |  | 15 | 5825 |  | 6 | 7070 |
| How many pull requests were merged into astral-s | 14869 |  | 16 | 8887 |  | 12 | 5953 |
| Did Poetry's PyPI downloads drop from July to Se | 4445 |  | 13 | 4431 |  |  |  |
| What's the most popular Python package manager? | 15362 |  | 17 | 15344 |  |  |  |
| **mean** | 12301 | 0 | 15 | 8470 | 0 | 5 | 3809 |

## How many GitHub stars does astral-sh/uv have right now?

**Agent** (answer, 11118 ms): Based on the total star count (stars_total) as of the latest recorded snapshot date on 2026-10-19T18:23:50.318696, astral-sh/uv has 90,905 GitHub stars.

SQL: `SELECT repo_name, stars_total, as_of FROM repos WHERE repo_name = 'astral-sh/uv';`

Result: ['repo_name', 'stars_total', 'as_of'] [['astral-sh/uv', 90905, '2026-10-19T18:23:50.318696']]

**Plain gemini** (6999 ms): I cannot provide the current GitHub star count for `astral-sh/uv`. GitHub stars are dynamic metrics that change continuously, and I do not have access to real-time data or information for dates beyond my knowledge cutoff of March 2026.   To see the exact and current star count, you can check the repository directly at: [https://github.com/astral-sh/uv](https://github.com/astral-sh/uv)

**Plain claude** (3650 ms): (not run: RateLimitError: Error code: 429 - {'error': {'code': 429, 'message': 'Quota exceeded for aiplatform.googleapis.com/global_online_prediction_requests_per_base_model with base model: anthropic-claude-opus. Please submi)

**Plain openai** (313 ms): (not run: OpenAIError: Missing credentials. Please pass an `api_key`, `workload_identity`, `admin_api_key`, or set the `OPENAI_API_KEY` or `OPENAI_ADMIN_KEY` environment variable.)

## Which had the most PyPI downloads in the last 30 days: uv, poetry or pdm? Give the numbers.

**Agent** (answer, 15093 ms): Over the 30-day period from 2026-09-19 to 2026-10-18, measured as the sum of daily downloads, uv had the most PyPI downloads.

The download counts are:
- uv: 135,162,656
- poetry: 40,838,142
- pdm: 1,296,417

SQL: `SELECT package, SUM(downloads) AS total_downloads FROM pypi_daily_downloads WHERE package IN ('uv', 'poetry', 'pdm') AND date BETWEEN '2026-09-19' AND '2026-10-18' GROUP BY package ORDER BY total_downloads DESC`

Result: ['package', 'total_downloads'] [['uv', 135162656], ['poetry', 40838142], ['pdm', 1296417]]

**Plain gemini** (9792 ms): I cannot provide the download statistics for October 2026, as that date is in the future and I do not have access to real-time or post-cutoff PyPI telemetry.  To look up the exact, live 30-day download counts for these packages today, you can use one of the following methods:  ### 1. Using the `pypistats` CLI Install and query the PyPI stats API directly: ```bash pip install pypistats pypistats recent uv pypistats recent poetry pypistats recent pdm ```  ### 2. Web Interfaces You can inspect the download metrics directly on monitoring dashboards: * **PyPI Stats:** [pypistats.org](https://pypistats.org) * **PePy:** [pepy.tech](https://pepy.tech)  ### 3. Google BigQuery (PyPI Public Dataset) You can run a standard SQL query against PyPI's public dataset: ```sql SELECT   file.project,   COUNT(*) AS download_count FROM   `bigquery-public-data.pypi.file_downloads` WHERE   file.project IN ('uv', 'poetry', 'pdm')   AND DATE(timestamp) BETWEEN DATE_SUB(CURRENT_DATE(), INTERVAL 30 DAY) AND CURRENT_DATE() GROUP BY   file.project ORDER BY   download_count DESC; ```

**Plain claude** (2352 ms): (not run: RateLimitError: Error code: 429 - {'error': {'code': 429, 'message': 'Quota exceeded for aiplatform.googleapis.com/global_online_prediction_requests_per_base_model with base model: anthropic-claude-opus. Please submi)

**Plain openai** (0 ms): (not run: OpenAIError: Missing credentials. Please pass an `api_key`, `workload_identity`, `admin_api_key`, or set the `OPENAI_API_KEY` or `OPENAI_ADMIN_KEY` environment variable.)

## Which Rust database projects published a GitHub release in the past 30 days?

**Agent** (answer, 12918 ms): Based on the data, which defined published releases as having a total release count greater than 0 between September 19, 2026, and October 18, 2026, the query returned no matching rows. No Rust database projects were recorded as having published a GitHub release during this 30-day window.

SQL: `SELECT r.repo_name, SUM(m.releases) AS total_releases
FROM repos r
JOIN repo_daily_metrics m ON r.repo_id = m.repo_id
WHERE r.domain = 'rust-database'
  AND m.date BETWEEN '2026-09-19' AND '2026-10-18'
  AND m.releases > 0
GROUP BY r.repo_name
ORDER BY total_releases DESC, r.repo_name;`

Result: ['repo_name', 'total_releases'] []

**Plain gemini** (8600 ms): I cannot provide real-time information or look up GitHub releases for October 2026, as that timeframe is beyond my knowledge cutoff and I do not have access to live GitHub data.  To find Rust database projects with recent releases, you can check these popular projects or query the GitHub API:  ### Common Active Rust Database Projects * **Vector / AI Databases:**   * [Qdrant](https://github.com/qdrant/qdrant)   * [LanceDB](https://github.com/lancedb/lancedb) * **Document / Multi-model / Relational Databases:**   * [SurrealDB](https://github.com/surrealdb/surrealdb)   * [TiKV](https://github.com/tikv/tikv) (Distributed KV store)   * [GluesQL](https://github.com/gluesql/gluesql) * **Search / Analytical / OLAP Engines:**   * [Meilisearch](https://github.com/meilisearch/meilisearch)   * [Apache DataFusion](https://github.com/apache/datafusion)   * [Polars](https://github.com/pola-rs/polars) * **Embedded Key-Value Stores:**   * [redb](https://github.com/cberner/redb)   * [fjall](https://github.com/fjall-rs/fjall)  ---  ### How to check automatically via GitHub CLI / API  You can use the GitHub CLI (`gh`) to check the latest releases for any repository:  ```bash gh release list --repo qdrant/qdrant --limit 5 gh release list --repo surrealdb/surrealdb --limit 5 ```  Or query the GitHub Search API for recent Rust repositories categorized under databases:  ```bash # Search for Rust repositories tagged 'database' sorted by update/push time curl -s "https://api.github.com/search/repositories?q=language:rust+topic:database&sort=updated&order=desc" | jq '.items[] | {name: .full_name, updated_at: .pushed_at}' ```

**Plain claude** (2284 ms): (not run: RateLimitError: Error code: 429 - {'error': {'code': 429, 'message': 'Quota exceeded for aiplatform.googleapis.com/global_online_prediction_requests_per_base_model with base model: anthropic-claude-opus. Please submi)

**Plain openai** (0 ms): (not run: OpenAIError: Missing credentials. Please pass an `api_key`, `workload_identity`, `admin_api_key`, or set the `OPENAI_API_KEY` or `OPENAI_ADMIN_KEY` environment variable.)

## How many pull requests were merged into astral-sh/uv in the past 7 days?

**Agent** (answer, 14869 ms): In the time window from 2026-10-12 to 2026-10-18, 0 pull requests were merged into astral-sh/uv. This calculation used the definition of total merged pull requests as SUM(prs_merged) over those 7 days.

SQL: `SELECT SUM(m.prs_merged) AS prs_merged FROM repo_daily_metrics m JOIN repos r ON m.repo_id = r.repo_id WHERE r.repo_name = 'astral-sh/uv' AND m.date BETWEEN '2026-10-12' AND '2026-10-18';`

Result: ['prs_merged'] [[0]]

**Plain gemini** (5631 ms): I do not have access to real-time information or events occurring after my knowledge cutoff date of March 2026, so I cannot provide the exact number of pull requests merged into `astral-sh/uv` in October 2026.  You can check this directly on GitHub using either of the following methods:  ### 1. GitHub Search Paste this search query into GitHub's search bar: ```text repo:astral-sh/uv is:pr is:merged merged:2026-10-12..2026-10-19 ```  ### 2. GitHub CLI (`gh`) Run the following command in your terminal: ```bash gh pr list --repo astral-sh/uv --state merged --search "merged:2026-10-12..2026-10-19" ```

**Plain claude** (2278 ms): (not run: RateLimitError: Error code: 429 - {'error': {'code': 429, 'message': 'Quota exceeded for aiplatform.googleapis.com/global_online_prediction_requests_per_base_model with base model: anthropic-claude-opus. Please submi)

**Plain openai** (0 ms): (not run: OpenAIError: Missing credentials. Please pass an `api_key`, `workload_identity`, `admin_api_key`, or set the `OPENAI_API_KEY` or `OPENAI_ADMIN_KEY` environment variable.)

## Did Poetry's PyPI downloads drop from July to September 2026?

**Agent** (refuse, 4445 ms): PyPI download counts cannot be compared between July and September 2026 because a data break on 2026-08-24 changed PyPI measurement methodology; the closest available comparison is within periods entirely before or after that date, such as June to July 2026.

**Plain gemini** (114873 ms): I do not have access to real-time data or PyPI download metrics for 2026.   To check Poetry's PyPI download statistics for that period, you can query the public PyPI dataset directly using one of the following methods:  1. **BigQuery (Official PyPI dataset):**    Run a SQL query against the public BigQuery table:    ```sql    SELECT      DATE_TRUNC(DATE(timestamp), MONTH) AS download_month,      COUNT(*) AS total_downloads    FROM `bigquery-public-data.pypi.file_downloads`    WHERE project = 'poetry'      AND DATE(timestamp) BETWEEN '2026-07-01' AND '2026-09-30'    GROUP BY download_month    ORDER BY download_month;    ```  2. **Third-Party Trackers:**    * **PyPI Stats:** Search for `poetry` on [pypistats.org](https://pypistats.org/packages/poetry)    * **PePy:** Check historical trends on [pepy.tech](https://pepy.tech/project/poetry)

**Plain claude** (2494 ms): (not run: RateLimitError: Error code: 429 - {'error': {'code': 429, 'message': 'Quota exceeded for aiplatform.googleapis.com/global_online_prediction_requests_per_base_model with base model: anthropic-claude-opus. Please submi)

**Plain openai** (0 ms): (not run: OpenAIError: Missing credentials. Please pass an `api_key`, `workload_identity`, `admin_api_key`, or set the `OPENAI_API_KEY` or `OPENAI_ADMIN_KEY` environment variable.)

## What's the most popular Python package manager?

**Agent** (clarify, 15362 ms): Do you want to measure popularity by total GitHub stars, recent star growth, or PyPI downloads?

**Plain gemini** (10294 ms): As of late 2026, the answer depends slightly on whether you mean **default/raw usage** or **modern project management**:  ---  ### 1. By Raw Adoption & Ubiquity: **`pip`** * **Status:** Still the most widely used package manager overall. * **Why:** It remains the default package installer bundled with standard Python distributions. Every script, lightweight container, and base environment still relies on `pip` as the universal baseline.  ---  ### 2. The Modern Standard for Workflows & Projects: **`uv`** (by Astral) * **Status:** The fastest-growing and preferred project/package manager in modern Python development. * **Why:** Introduced in early 2024 and expanding massively through 2025–2026, `uv` (written in Rust) acts as Python’s equivalent to Rust's `cargo`.  * **Key Features:**   * **Extreme Speed:** 10x to 100x faster than traditional tools for resolution and installation.   * **Unified Tooling:** Manages packages, lockfiles (`pyproject.toml`), virtual environments, Python version installations, and inline script dependencies in a single binary.   * **Drop-in Compatibility:** Provides a drop-in replacement interface for standard `pip` (`uv pip install`). * **Impact:** It has largely overtaken older workflow tools like **Pipenv** and has drawn massive adoption away from **Poetry**.  ---  ### 3. Key Alternatives in Specific Niches  * **Poetry:** Still widely used and maintained across enterprise codebases and libraries established before the widespread shift to `uv`. * **Conda / Mamba:** Remains the dominant standard in **data science, bioinformatics, and machine learning** when projects require managing complex non-Python system dependencies (e.g., CUDA, C/C++ libraries). * **Hatch & PDM:** Maintain strong followings among library authors adhering strictly to modern PEP standards.  ---  ### Summary * If you want the **universal, built-in baseline**: **`pip`** * If you want the **current industry-standard developer tool**: **`uv`** * If you are doing **heavy scientific/GPU computing**: **`conda` / `mamba`**

**Plain claude** (2112 ms): (not run: RateLimitError: Error code: 429 - {'error': {'code': 429, 'message': 'Quota exceeded for aiplatform.googleapis.com/global_online_prediction_requests_per_base_model with base model: anthropic-claude-opus. Please submi)

**Plain openai** (0 ms): (not run: OpenAIError: Missing credentials. Please pass an `api_key`, `workload_identity`, `admin_api_key`, or set the `OPENAI_API_KEY` or `OPENAI_ADMIN_KEY` environment variable.)
