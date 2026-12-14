-- Schema of data/fomo.duckdb, the METRICS database the agent queries (read-only).
-- The corpus exports it from its own tables at the end of every publish (metrics_db.py):
-- no second collector, no extra API calls. Raw tables below, then the semantic-layer views
-- the agent is told about (src/agent/agent/schema_context.py); the gold-SQL benchmark is
-- written against the views.

-- ---------- raw tables ----------

CREATE TABLE IF NOT EXISTS repo_meta (
    repo_id      BIGINT PRIMARY KEY,   -- GitHub numeric id: stable across renames/transfers
    repo_name    TEXT NOT NULL,        -- current owner/name
    domain       TEXT NOT NULL,        -- the area (config/areas.yaml) the repo is filed under
    language     TEXT,
    created_at   DATE,                 -- not collected yet (NULL)
    first_seen   TIMESTAMP
);

CREATE TABLE IF NOT EXISTS repo_aliases (
    name         TEXT PRIMARY KEY,     -- lower(owner/name)
    repo_id      BIGINT NOT NULL
);

-- One row per observation of a repo's state (every corpus state check, normally daily).
CREATE TABLE IF NOT EXISTS repo_snapshots (
    repo_id      BIGINT NOT NULL,
    fetched_at   TIMESTAMP NOT NULL,
    stars_total  INTEGER,
    forks_total  INTEGER,              -- not collected yet (NULL)
    open_issues  INTEGER,              -- not collected yet (NULL)
    archived     BOOLEAN,
    pushed_at    TIMESTAMP,
    PRIMARY KEY (repo_id, fetched_at)
);

-- Events. The corpus knows releases (one per release note it stores); pushes and merged PRs
-- are not collected yet, so pushes / prs_merged are 0 in the views below.
CREATE TABLE IF NOT EXISTS repo_events (
    event_id     TEXT PRIMARY KEY,
    repo_id      BIGINT NOT NULL,
    type         TEXT NOT NULL,        -- ReleaseEvent (PushEvent, PullRequestEvent reserved)
    action       TEXT,
    merged       BOOLEAN,
    created_at   TIMESTAMP NOT NULL
);

CREATE TABLE IF NOT EXISTS hn_stories (
    story_id     BIGINT PRIMARY KEY,
    repo_id      BIGINT NOT NULL,
    title        TEXT,
    url          TEXT,
    score        INTEGER,              -- points at fetch time
    num_comments INTEGER,
    posted_at    TIMESTAMP,
    fetched_at   TIMESTAMP
);

-- Reserved (empty until a PyPI / deps.dev source is added to the corpus).
CREATE TABLE IF NOT EXISTS packages (
    package      TEXT PRIMARY KEY,
    repo_id      BIGINT NOT NULL
);

CREATE TABLE IF NOT EXISTS pypi_daily_downloads (
    package      TEXT NOT NULL,
    date         DATE NOT NULL,
    downloads    BIGINT,
    PRIMARY KEY (package, date)
);

CREATE TABLE IF NOT EXISTS deps_dependents (
    package          TEXT NOT NULL,
    date             DATE NOT NULL,
    dependents_count BIGINT,
    PRIMARY KEY (package, date)
);

CREATE TABLE IF NOT EXISTS gharchive_daily (
    repo_id       BIGINT NOT NULL,
    date          DATE NOT NULL,
    watch_events  INTEGER,
    push_events   INTEGER,
    PRIMARY KEY (repo_id, date)
);

-- Known measurement changes. The agent must check this before comparing across dates.
CREATE TABLE IF NOT EXISTS data_breaks (
    source       TEXT NOT NULL,
    metric       TEXT NOT NULL,
    break_date   DATE NOT NULL,
    note         TEXT,
    PRIMARY KEY (source, metric, break_date)
);

CREATE TABLE IF NOT EXISTS ingestion_log (
    run_id            TEXT NOT NULL,
    repo_id           BIGINT NOT NULL,
    fetched_at        TIMESTAMP NOT NULL,
    hours_since_last  DOUBLE,
    tier              TEXT,
    api_calls         INTEGER,
    stars_before      INTEGER,
    stars_after       INTEGER,
    new_events        INTEGER,
    gap_detected      BOOLEAN,
    changed           BOOLEAN,
    rate_limit_left   INTEGER,
    error             TEXT
);

-- Today's hot-list position of each repo in its area (from the corpus select stage).
CREATE TABLE IF NOT EXISTS repo_trend (
    repo_id      BIGINT NOT NULL,
    area         TEXT NOT NULL,
    status       TEXT,                 -- hot | seed | retained
    rank         INTEGER,              -- NULL when not in today's top N
    stars        INTEGER,
    stars_30d    INTEGER,              -- stars gained in the last 30 days (GitHub star history)
    burst        BOOLEAN,              -- most of those stars arrived on one day: treat with care
    language     TEXT,
    description  TEXT,                 -- the project's one-line GitHub description
    measured_at  TIMESTAMP,
    PRIMARY KEY (repo_id, area)
);

-- Which corpus data this export came from.
CREATE TABLE IF NOT EXISTS export_meta (
    exported_at          TIMESTAMP,
    corpus_data_version  TEXT,
    note                 TEXT
);

-- ---------- seed data ----------

INSERT OR IGNORE INTO data_breaks VALUES
    ('pypi', 'downloads', DATE '2026-08-24',
     'PyPI stopped counting non-artifact (metadata) requests; counts before and after are not comparable'),
    ('gharchive', 'watch_events', DATE '2025-05-23',
     'GH Archive event capture degraded (issues #310, #320); do not use for stars after this date');

-- ---------- semantic layer (views the agent queries) ----------

CREATE OR REPLACE VIEW repos AS
SELECT m.repo_id, m.repo_name, m.domain, m.language, m.created_at,
       s.stars_total, s.forks_total, s.archived, s.pushed_at, s.as_of
FROM repo_meta m
LEFT JOIN (
    SELECT repo_id,
           arg_max(stars_total, fetched_at) AS stars_total,
           arg_max(forks_total, fetched_at) AS forks_total,
           arg_max(archived,    fetched_at) AS archived,
           arg_max(pushed_at,   fetched_at) AS pushed_at,
           max(fetched_at)                  AS as_of
    FROM repo_snapshots GROUP BY repo_id
) s USING (repo_id);

-- Star/fork deltas between consecutive days we have snapshots for.
-- NOTE: if a day or two is missing, its delta lands on the next day we fetched; after a longer gap
-- (previous snapshot more than 3 days earlier) the delta is NULL (not measured), so e.g. 54 days of
-- stars are not counted as one day's.
CREATE OR REPLACE VIEW repo_stars_daily AS
WITH last_per_day AS (
    SELECT repo_id, CAST(fetched_at AS DATE) AS date,
           arg_max(stars_total, fetched_at) AS stars_total,
           arg_max(forks_total, fetched_at) AS forks_total
    FROM repo_snapshots GROUP BY ALL
)
SELECT repo_id, date,
       CASE WHEN lag(date) OVER w >= date - 3 THEN stars_total - lag(stars_total) OVER w END AS stars_new,
       CASE WHEN lag(date) OVER w >= date - 3 THEN forks_total - lag(forks_total) OVER w END AS forks_new
FROM last_per_day
WINDOW w AS (PARTITION BY repo_id ORDER BY date);

CREATE OR REPLACE VIEW repo_activity_daily AS
SELECT repo_id, CAST(created_at AS DATE) AS date,
       count(*) FILTER (WHERE type = 'PushEvent')                                     AS pushes,
       count(*) FILTER (WHERE type = 'PullRequestEvent'
                          AND (action = 'merged' OR (action = 'closed' AND merged)))  AS prs_merged,
       count(*) FILTER (WHERE type = 'ReleaseEvent' AND action = 'published')         AS releases
FROM repo_events GROUP BY ALL;

-- Main metrics view: one row per repo per day that has any data.
CREATE OR REPLACE VIEW repo_daily_metrics AS
SELECT COALESCE(s.repo_id, a.repo_id) AS repo_id,
       COALESCE(s.date, a.date)       AS date,
       COALESCE(s.stars_new, 0)       AS stars_new,
       COALESCE(s.forks_new, 0)       AS forks_new,
       COALESCE(a.pushes, 0)          AS pushes,
       COALESCE(a.prs_merged, 0)      AS prs_merged,
       COALESCE(a.releases, 0)        AS releases
FROM repo_stars_daily s
FULL OUTER JOIN repo_activity_daily a
  ON s.repo_id = a.repo_id AND s.date = a.date;

-- Hot-list view: the single source for "what is hot / gained the most stars in an area".
-- Rank by stars_30d (seeds have rank NULL but the same stars_30d); description says what the project is.
CREATE OR REPLACE VIEW repo_trends AS
SELECT t.repo_id, m.repo_name, t.area, t.status, t.rank, t.stars, t.stars_30d, t.burst,
       t.language, t.description, t.measured_at
FROM repo_trend t JOIN repo_meta m USING (repo_id);
