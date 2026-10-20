# Agent vs plain LLMs (2026-10-19T15:14:44)
Agent: gemini-3.8-flash, retriever none, database data/fomo.duckdb. Plain models get the bare question and today's date (2026-10-19).

## Agent latency per step (ms)

| question | total | retrieve | schema | plan | retry | query | answer |
|---|---:|---:|---:|---:|---:|---:|---:|
| How many GitHub stars does astral-sh/uv have rig | 17352 |  | 17 | 9941 |  | 3 | 7388 |
| Which had the most PyPI downloads in the last 30 | 418762 |  | 17 | 414469 |  | 58 | 4217 |
| Which Rust database projects published a GitHub  | 19206 |  | 26 | 4634 |  | 5 | 14540 |
| How many pull requests were merged into astral-s | 12881 |  | 15 | 7533 |  | 4 | 5327 |
| Did Poetry's PyPI downloads drop from July to Se | 57219 |  | 39 | 57176 |  |  |  |
| What's the most popular Python package manager? | 25703 |  | 34 | 17316 |  | 3 | 8347 |
| **mean** | 91854 | 0 | 25 | 85178 | 0 | 12 | 6636 |

## How many GitHub stars does astral-sh/uv have right now?

**Agent** (answer, 17352 ms): According to the latest recorded snapshot as of 2026-10-19T18:23:50.318696, and defined as the total stars recorded in the repos table, astral-sh/uv has 90905 GitHub stars.

SQL: `SELECT repo_name, stars_total, as_of FROM repos WHERE repo_name = 'astral-sh/uv';`

Result: ['repo_name', 'stars_total', 'as_of'] [['astral-sh/uv', 90905, '2026-10-19T18:23:50.318696']]

**Plain gemini_search** (9255 ms): As of October 19, 2026, the **astral-sh/uv** repository has approximately **90,900 stars** (recorded at **90,891 stars**).   *(Note: Live star counts on GitHub fluctuate continuously as users add or remove stars.)*

## Which had the most PyPI downloads in the last 30 days: uv, poetry or pdm? Give the numbers.

**Agent** (answer, 418762 ms): Between 2026-09-19 and 2026-10-18, uv had the most PyPI downloads (measured as total downloads over this period). 

Here are the numbers:
- uv: 135,162,656 downloads
- poetry: 40,838,142 downloads
- pdm: 1,296,417 downloads

SQL: `SELECT package, SUM(downloads) AS total_downloads
FROM pypi_daily_downloads
WHERE package IN ('uv', 'poetry', 'pdm')
  AND date BETWEEN '2026-09-19' AND '2026-10-18'
GROUP BY package
ORDER BY total_downloads DESC;`

Result: ['package', 'total_downloads'] [['uv', 135162656], ['poetry', 40838142], ['pdm', 1296417]]

**Plain gemini_search** (16625 ms): **uv** had the most PyPI downloads over the last 30 days.   According to PyPI download statistics (via [PyPI Stats](https://pypistats.org/)):  1. **`uv`**: **~127.8 million** downloads (127,754,131) 2. **`poetry`**: **~40.4 million** downloads (40,432,193)* 3. **`pdm`**: **~5.4 million** downloads (5,425,998)  *(Note: Even if you include its underlying build backend `poetry-core` at ~85.7M downloads, `uv` still leads by a substantial margin).*

## Which Rust database projects published a GitHub release in the past 30 days?

**Agent** (answer, 19206 ms): Based on the data for published GitHub releases (defined as the sum of daily releases) between September 19, 2026, and October 18, 2026, the query returned no matching rows. There are no Rust database projects recorded with releases in this 30-day period.

SQL: `SELECT r.repo_name, SUM(m.releases) AS releases_count
FROM repos r
JOIN repo_daily_metrics m ON r.repo_id = m.repo_id
WHERE r.domain = 'rust-database'
  AND m.date BETWEEN '2026-09-19' AND '2026-10-18'
GROUP BY r.repo_name
HAVING SUM(m.releases) > 0
ORDER BY releases_count DESC, r.repo_name ASC;`

Result: ['repo_name', 'releases_count'] []

**Plain gemini_search** (43704 ms): For the 30-day window from **September 19, 2026 to October 19, 2026**, the following prominent open-source Rust database and analytical database engine projects published releases on GitHub:  ---  ### 1. **SurrealDB** (`surrealdb/surrealdb`) * **Category:** Multi-model database (document, graph, and relational) * **Latest Release:** [`v3.3.0`](https://github.com/surrealdb/surrealdb/releases/tag/v3.3.0) * **Release Date:** September 29, 2026 * **Summary:** A point release addressing security patches and query engine improvements.  ---  ### 2. **LanceDB** (`lancedb/lancedb`) * **Category:** Embedded vector database and multimodal AI retrieval engine * **Latest Release:** [`v0.40.0`](https://github.com/lancedb/lancedb/releases/tag/v0.40.0) (followed by `v0.41.0-beta.0`) * **Release Date:** October 7, 2026 (with release branch maintenance updates through mid-October) * **Summary:** Stable release updating the core Lance engine to 13.0.0 alongside improved Java/Node/Rust runtime bindings and index compaction improvements.  ---  ### 3. **Apache DataFusion** (`apache/datafusion`) * **Category:** Extensible in-memory SQL query engine and embeddable analytical database library * **Latest Release:** [`55.2.0`](https://github.com/apache/datafusion/releases/tag/55.2.0) * **Release Date:** October 7, 2026 * **Summary:** A patch release following the 55.x series, providing planner optimizations and Parquet execution bug fixes.    *(Related ecosystem subprojects also published releases during this window: **DataFusion Ballista 55.0.0** on October 3, 2026, and **DataFusion Comet 1.1.0** on October 1, 2026).*  ---  *(Note: Embedded key-value store **redb** released `v4.3.0` on September 15, 2026, and vector search engine **Qdrant** released `v1.19.1` in early September 2026, both landing just outside the 30-day cutoff).*

## How many pull requests were merged into astral-sh/uv in the past 7 days?

**Agent** (answer, 12881 ms): Between October 12, 2026, and October 18, 2026, 0 pull requests were merged into astral-sh/uv, defined as the sum of merged pull requests over this time window.

SQL: `SELECT SUM(m.prs_merged) AS prs_merged
FROM repo_daily_metrics m
JOIN repos r ON m.repo_id = r.repo_id
WHERE r.repo_name = 'astral-sh/uv'
  AND m.date BETWEEN DATE '2026-10-12' AND DATE '2026-10-18';`

Result: ['prs_merged'] [[0]]

**Plain gemini_search** (597309 ms): (not run: ServerError: 503 UNAVAILABLE. {'error': {'code': 503, 'message': 'The service is currently unavailable.', 'status': 'UNAVAILABLE'}})

## Did Poetry's PyPI downloads drop from July to September 2026?

**Agent** (error, 57219 ms): Sorry, I couldn't answer that: LLM call failed: ClientError: 429 RESOURCE_EXHAUSTED. {'error': {'code': 429, 'message': 'Resource exhausted. Please try again later. Please refer to https://cloud.google.com/vertex-ai/generative-ai/docs/error-code-429 for more details.', 'status': 'RESOURCE_EXHAUSTED'}}

**Plain gemini_search** (186503 ms): **Yes**, Poetry’s PyPI downloads dropped from July to September 2026.   * **Mid-2026 (July / August):** Monthly downloads for `poetry` on PyPI were running between **~66 million and ~78 million**. * **September / October 2026:** Monthly downloads dropped to approximately **40.4 million** (with daily rates averaging around 680,000 and weekly totals around 10.1 million).  This drop was largely accelerated by widespread developer and CI/CD migrations toward faster Rust-based packaging alternatives like `uv`, which surpassed Poetry in monthly installs earlier in the year and continued to capture pipeline traffic.

## What's the most popular Python package manager?

**Agent** (partial, 25703 ms): Based on total GitHub stars as of the latest snapshot, astral-sh/uv is the most popular with 90,905 stars. It is followed by python-poetry/poetry (34,307 stars), pypa/pip (10,293 stars), pdm-project/pdm (8,662 stars), and pypa/pip-tools (8,004 stars). However, this data cannot show real-world usage or runtime adoption across Python environments, as GitHub stars reflect community interest on GitHub rather than actual day-to-day adoption.

SQL: `SELECT repo_name, stars_total FROM repos WHERE domain = 'python-packaging' ORDER BY stars_total DESC LIMIT 5;`

Result: ['repo_name', 'stars_total'] [['astral-sh/uv', 90905], ['python-poetry/poetry', 34307], ['pypa/pip', 10293], ['pdm-project/pdm', 8662], ['pypa/pip-tools', 8004]]

**Plain gemini_search** (14929 ms): **`pip`** remains the most popular and ubiquitous package manager in Python.   Because it comes pre-installed with standard Python distributions, `pip` is used universally across local setups, Docker containers, and CI/CD pipelines, accounting for the vast majority of all package installations.  However, the Python packaging landscape distinguishes between the basic installer (`pip`) and more feature-rich, modern project/dependency managers:  1. **The Default Standard: `pip`**    * **Best for:** Direct, quick installations, standard scripts, and Docker/CI environments.    * **Why it's #1 in volume:** Bundled with Python by default, supported by every tutorial and tool, and serves as the baseline for Python packaging.  2. **The Modern Breakout: `uv` (by Astral)**    * **Best for:** Blazing-fast package resolution, project management, and virtual environment handling.    * **Status:** Built in Rust, `uv` has seen explosive adoption across the Python ecosystem. It acts as an extremely fast, drop-in replacement for `pip`, `pip-tools`, `virtualenv`, `pipx`, and `pyenv`. For new projects and performance-critical workflows, it has become one of the top developer favorites.  3. **The Workflow & Application Favorite: `Poetry`**    * **Best for:** Deterministic dependency resolution, application packaging, and publishing to PyPI.    * **Status:** Has long been the most popular choice for teams wanting clean lockfiles (`poetry.lock`), dependency isolation, and simple build/publish workflows via `pyproject.toml`.  4. **The Scientific Computing Standard: `conda` (along with `mamba` and `pixi`)**    * **Best for:** Data science, machine learning, and workflows requiring non-Python binary dependencies (C/C++, CUDA, Fortran).    * **Status:** Remains the standard in academic, enterprise data science, and ML engineering.  ### Summary * By **raw installation volume and ubiquity**: **`pip`** is the clear #1. * By **developer momentum and modern adoption**: **`uv`** and **`Poetry`** are the most popular choices for modern project and dependency management.
