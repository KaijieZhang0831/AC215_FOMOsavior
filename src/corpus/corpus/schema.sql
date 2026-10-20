-- FOMOsavior document corpus, schema v1
-- People define areas (config/areas.yaml); the program ranks projects into them daily (area_member);
-- for every tracked project it keeps cleaned, versioned documents (doc). Chunking, embeddings and any
-- graph are built downstream by the RAG team from doc.

-- ---------- membership ----------

-- Which projects an area follows. Written by `corpus rank` once a day.
CREATE TABLE IF NOT EXISTS area_member (
    area          TEXT NOT NULL,
    repo_name     TEXT NOT NULL,                   -- current owner/name
    status        TEXT NOT NULL,                   -- hot (in today's top N) | retained (was hot in the last 365 d) | seed
    rank          INTEGER,                         -- today's rank by 30-day stars, NULL when not hot
    stars         INTEGER,
    stars_30d     INTEGER,
    burst         BOOLEAN,                         -- > half of the 30-day stars on one day: treat with care
    language      TEXT,
    description   TEXT,
    first_seen    TIMESTAMP NOT NULL,
    last_hot_at   TIMESTAMP,
    updated_at    TIMESTAMP NOT NULL,
    PRIMARY KEY (area, repo_name)
);

-- 30-day star velocity per repo, cached for a day so ranking does not re-measure the same repo.
CREATE TABLE IF NOT EXISTS repo_velocity (
    repo_name     TEXT PRIMARY KEY,
    measured_at   TIMESTAMP NOT NULL,
    stars         INTEGER,
    stars_30d     INTEGER,
    burst         BOOLEAN
);

-- ---------- raw ----------

-- Every 200 response, immutable. Lets us re-run the cleaning without re-fetching.
CREATE TABLE IF NOT EXISTS raw_fetch (
    fetch_id      TEXT PRIMARY KEY,                -- sha1(url | params | fetched_at)
    source        TEXT NOT NULL,                   -- github | hn
    source_url    TEXT NOT NULL,
    http_status   INTEGER,
    etag          TEXT,
    fetched_at    TIMESTAMP NOT NULL,
    payload       JSON
);

-- ---------- documents ----------

-- One cleaned text unit. Versioned: a changed text gets a new row, the old row gets valid_to.
CREATE TABLE IF NOT EXISTS doc (
    doc_id        TEXT NOT NULL,                   -- stable, readable: gh_readme:<repo_id>, gh_release:<repo_id>:<tag>, hn_story:<id>
    doc_type      TEXT NOT NULL,                   -- readme | release_note | hn_story   (reserved: issue | pypi_desc | changelog | docs_page)
    source        TEXT NOT NULL,                   -- github | hn
    source_url    TEXT,                            -- human URL, for citations
    repo_id       BIGINT,                          -- GitHub numeric id; stable across renames
    repo_name     TEXT,                            -- current owner/name
    domain        TEXT,                            -- area key from config/areas.yaml (first area the repo qualifies for)
    title         TEXT,
    text          TEXT NOT NULL,                   -- cleaned markdown (badges, images, HTML tags, comments removed)
    lang          TEXT,                            -- ISO 639-1 guess
    n_chars       INTEGER,
    event_time    TIMESTAMP,                       -- when the content happened in the world: published_at, posted_at, last push for a README
    valid_from    TIMESTAMP NOT NULL,              -- when we observed this version
    valid_to      TIMESTAMP,                       -- NULL = current version
    content_hash  TEXT NOT NULL,                   -- sha256(text); same hash => no new version
    fetch_id      TEXT,                            -- provenance -> raw_fetch
    meta          JSON,                            -- type-specific extras (tag_name, points, topics, license, ...)
    PRIMARY KEY (doc_id, valid_from)
);

-- ---------- ops ----------

-- Incremental state per (source, repo): what we sent last time and when to come back.
CREATE TABLE IF NOT EXISTS source_cursor (
    source        TEXT NOT NULL,                   -- gh_repo | gh_readme | gh_release | hn
    scope_id      TEXT NOT NULL,                   -- lower(owner/name)
    cursor        JSON,                            -- {etag, since, state ...}
    interval_hours DOUBLE,
    last_run_at   TIMESTAMP,
    next_due_at   TIMESTAMP,
    last_status   TEXT,                            -- ok | unchanged | error | gone
    PRIMARY KEY (source, scope_id)
);

-- One row per run (select/rank, fetch/ingest, process, publish).
CREATE TABLE IF NOT EXISTS ingest_run (
    run_id        TEXT PRIMARY KEY,
    kind          TEXT,                            -- rank | fetch
    started_at    TIMESTAMP,
    finished_at   TIMESTAMP,
    repos_visited INTEGER,
    api_calls     INTEGER,                         -- HTTP requests made
    quota_used    INTEGER,                         -- GitHub points that counted (304s do not)
    n_docs_new    INTEGER,
    n_docs_changed INTEGER,
    n_docs_unchanged INTEGER,
    error         TEXT
);

-- Results of the built-in checks (preflight before a cycle, postcheck after it).
CREATE TABLE IF NOT EXISTS health_check (
    run_id        TEXT NOT NULL,
    phase         TEXT NOT NULL,                   -- preflight | postcheck
    checked_at    TIMESTAMP NOT NULL,
    name          TEXT NOT NULL,
    ok            BOOLEAN NOT NULL,
    severity      TEXT NOT NULL,                   -- error | warn
    detail        TEXT
);

-- Quantitative pipeline metrics, one row per metric per run (trendable). ok is NULL for informational ones.
CREATE TABLE IF NOT EXISTS metric (
    run_id        TEXT NOT NULL,
    measured_at   TIMESTAMP NOT NULL,
    name          TEXT NOT NULL,                   -- coverage.readme_share, balance.max_area_share, drift.area_share_jsd, ...
    value         DOUBLE,
    target        TEXT,                            -- e.g. ">= 0.9"
    ok            BOOLEAN,
    severity      TEXT                             -- error | warn | info
);

-- Distributions measured per run; the previous run's rows are the drift baseline for the next one.
CREATE TABLE IF NOT EXISTS distribution (
    run_id        TEXT NOT NULL,
    measured_at   TIMESTAMP NOT NULL,
    dimension     TEXT NOT NULL,                   -- area_share | doc_type_share | lang_share | n_chars | stars_30d
    bucket        TEXT NOT NULL,
    share         DOUBLE,
    n             BIGINT
);

-- Dataset versions: sha256 over the sorted (doc_id, content_hash) pairs of all current documents.
CREATE TABLE IF NOT EXISTS data_version (
    version       TEXT PRIMARY KEY,
    created_at    TIMESTAMP NOT NULL,
    n_docs        BIGINT,
    n_projects    BIGINT,
    manifest      JSON
);

ALTER TABLE ingest_run ADD COLUMN IF NOT EXISTS data_version TEXT;

-- ---------- views ----------

CREATE OR REPLACE VIEW doc_current AS
SELECT * FROM doc WHERE valid_to IS NULL;

-- Today's hot list per area, best rank first.
CREATE OR REPLACE VIEW area_hot AS
SELECT area, rank, repo_name, stars, stars_30d, burst, language, description, first_seen
FROM area_member WHERE status IN ('hot', 'seed') ORDER BY area, rank NULLS LAST;

-- Coverage: per repo and doc type, how many current docs and how fresh. A repo missing a row has a gap.
CREATE OR REPLACE VIEW doc_coverage AS
SELECT repo_id, repo_name, domain, doc_type,
       count(*)        AS n_docs,
       max(valid_from) AS last_observed,
       max(event_time) AS newest_event
FROM doc WHERE valid_to IS NULL
GROUP BY ALL;
