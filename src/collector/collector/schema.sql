-- FOMOsavior schema v1
-- Raw tables are written by the collector. Views (bottom) are the
-- "semantic layer" the agent queries; the benchmark is written against the views.

-- ---------- raw tables ----------

CREATE TABLE IF NOT EXISTS repo_meta (
    repo_id      BIGINT PRIMARY KEY,   -- GitHub numeric id: stable across renames/transfers
    repo_name    TEXT NOT NULL,        -- current owner/name
    domain       TEXT NOT NULL,
    language     TEXT,
    created_at   DATE,
    first_seen   TIMESTAMP
);

-- Repo names as written in config/domains.yaml -> repo_id. The API follows renames and
-- transfers, so a configured name can differ from repo_meta.repo_name.
CREATE TABLE IF NOT EXISTS repo_aliases (
    name         TEXT PRIMARY KEY,     -- lower(owner/name)
    repo_id      BIGINT NOT NULL
);

-- One row per API fetch of a repo's current state.
CREATE TABLE IF NOT EXISTS repo_snapshots (
    repo_id      BIGINT NOT NULL,
    fetched_at   TIMESTAMP NOT NULL,
    stars_total  INTEGER,
    forks_total  INTEGER,
    open_issues  INTEGER,
    archived     BOOLEAN,
    pushed_at    TIMESTAMP,
    PRIMARY KEY (repo_id, fetched_at)
);

-- Deduplicated GitHub events (from /repos/{owner}/{repo}/events, polled incrementally).
CREATE TABLE IF NOT EXISTS repo_events (
    event_id     TEXT PRIMARY KEY,
    repo_id      BIGINT NOT NULL,
    type         TEXT NOT NULL,        -- PushEvent, PullRequestEvent, ReleaseEvent, ...
    action       TEXT,                 -- payload.action when present
    merged       BOOLEAN,              -- PullRequestEvent only; NULL if payload lacks it
                                       -- (current payloads do: merges arrive as action = 'merged')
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

CREATE TABLE IF NOT EXISTS packages (
    package      TEXT PRIMARY KEY,     -- PyPI name
    repo_id      BIGINT NOT NULL
);

CREATE TABLE IF NOT EXISTS pypi_daily_downloads (
    package      TEXT NOT NULL,
    date         DATE NOT NULL,
    downloads    BIGINT,               -- without mirrors
    PRIMARY KEY (package, date)
);

-- TODO: deps.dev collector. Only our own snapshots -> history starts when we start collecting.
CREATE TABLE IF NOT EXISTS deps_dependents (
    package          TEXT NOT NULL,
    date             DATE NOT NULL,
    dependents_count BIGINT,
    PRIMARY KEY (package, date)
);

-- TODO: GH Archive backfill (BigQuery) for history before we started collecting.
-- Unreliable after 2025-05-23 (see data_breaks).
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

-- One row per repo fetch. This is the training data for the MS3 refresh-scheduler model:
-- features = state before the fetch, label = did anything change (changed / new_events).
CREATE TABLE IF NOT EXISTS ingestion_log (
    run_id            TEXT NOT NULL,
    repo_id           BIGINT NOT NULL,
    fetched_at        TIMESTAMP NOT NULL,
    hours_since_last  DOUBLE,          -- NULL on first fetch
    tier              TEXT,            -- scheduler tier that picked this repo
    api_calls         INTEGER,
    stars_before      INTEGER,
    stars_after       INTEGER,
    new_events        INTEGER,
    gap_detected      BOOLEAN,         -- events page full of unseen events -> we probably missed some
    changed           BOOLEAN,         -- stars changed or new events
    rate_limit_left   INTEGER,
    error             TEXT
);

-- ---------- seed data ----------

INSERT OR IGNORE INTO data_breaks VALUES
    ('pypi', 'downloads', DATE '2026-08-24',
     'PyPI stopped counting non-artifact (metadata) requests; counts before and after are not comparable'),
    ('gharchive', 'watch_events', DATE '2025-05-23',
     'GH Archive event capture degraded (issues #310, #320); do not use for stars after this date');

-- ---------- semantic layer (views the agent queries) ----------

-- Latest known state of each repo.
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
-- NOTE: if a day is missing, its delta lands on the next day we fetched.
CREATE OR REPLACE VIEW repo_stars_daily AS
WITH last_per_day AS (
    SELECT repo_id, CAST(fetched_at AS DATE) AS date,
           arg_max(stars_total, fetched_at) AS stars_total,
           arg_max(forks_total, fetched_at) AS forks_total
    FROM repo_snapshots GROUP BY ALL
)
SELECT repo_id, date,
       stars_total - lag(stars_total) OVER w AS stars_new,
       forks_total - lag(forks_total) OVER w AS forks_new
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
