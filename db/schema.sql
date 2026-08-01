-- siege-coach schema
-- run once before loading data:
--   psql siege_coach < db/schema.sql

-- Required by schema_embeddings' vector column below (Phase 2 RAG). Must exist before that
-- CREATE TABLE runs, so it's declared here rather than left to scripts/embed_schema.py.
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS operators (
    id                  SERIAL PRIMARY KEY,
    name                TEXT NOT NULL,
    safename            TEXT NOT NULL UNIQUE,   -- e.g. "castle" — used for FK lookups
    realname            TEXT,
    birthplace          TEXT,
    age                 INTEGER,
    date_of_birth       TEXT,
    season_introduced   TEXT,                   -- e.g. "Y1S1"
    health              INTEGER,                -- 1 (low) to 3 (high)
    speed               INTEGER,                -- 1 (slow) to 3 (fast)
    unit                TEXT,                   -- e.g. "FBI SWAT"
    country_code        TEXT,
    roles               TEXT[],                 -- e.g. {Intel,"Front line"}
    side                TEXT                    -- 'attacker' or 'defender'
);

CREATE TABLE IF NOT EXISTS weapons (
    id              SERIAL PRIMARY KEY,
    name            TEXT NOT NULL UNIQUE,
    type            TEXT,                       -- e.g. "Assault Rifle", "Handgun"
    damage          INTEGER,
    fire_rate       INTEGER,
    ammo            INTEGER,
    max_ammo        INTEGER,
    difficulty      INTEGER,
    scopes          TEXT,
    barrels         TEXT,
    grips           TEXT
);

CREATE TABLE IF NOT EXISTS operator_weapons (
    operator_id     INTEGER REFERENCES operators(id) ON DELETE CASCADE,
    weapon_id       INTEGER REFERENCES weapons(id) ON DELETE CASCADE,
    PRIMARY KEY (operator_id, weapon_id)
);

CREATE TABLE IF NOT EXISTS maps (
    id              SERIAL PRIMARY KEY,
    name            TEXT NOT NULL,
    safename        TEXT NOT NULL UNIQUE,       -- lowercased, no spaces/underscores
    location        TEXT,
    release_date    TEXT,
    playlists       TEXT,
    map_reworked    TEXT
);

CREATE TABLE IF NOT EXISTS ranks (
    id              SERIAL PRIMARY KEY,
    name            TEXT NOT NULL,
    min_mmr         INTEGER,
    max_mmr         INTEGER,
    version         TEXT
);

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'ranks_name_version_key'
    ) THEN
        ALTER TABLE ranks ADD CONSTRAINT ranks_name_version_key UNIQUE (name, version);
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS seasons (
    id              SERIAL PRIMARY KEY,
    name            TEXT NOT NULL,
    map             TEXT,
    description     TEXT,
    code            TEXT UNIQUE,               -- e.g. "Y1S1"
    start_date      DATE
);

-- One row = one player in one round of the Season 5 ranked dataset.
CREATE TABLE IF NOT EXISTS round_performance (
    id                      BIGSERIAL PRIMARY KEY,
    dateid                  INTEGER,
    platform                TEXT,
    gamemode                TEXT,
    mapname_raw             TEXT,              -- original CSV value e.g. CLUB_HOUSE
    map_id                  INTEGER REFERENCES maps(id),
    matchid                 BIGINT,
    roundnumber             INTEGER,
    objectivelocation       TEXT,
    winrole                 TEXT,              -- 'Attacker' or 'Defender'
    endroundreason          TEXT,
    roundduration           INTEGER,           -- seconds
    clearancelevel          INTEGER,
    skillrank               TEXT,              -- e.g. 'Gold', 'Platinum'
    role                    TEXT,              -- 'Attacker' or 'Defender'
    team                    INTEGER,
    haswon                  BOOLEAN,
    operator_raw            TEXT,              -- original CSV value e.g. SWAT-CASTLE
    operator_id             INTEGER REFERENCES operators(id),
    nbkills                 INTEGER,
    isdead                  BOOLEAN,
    primaryweapon           TEXT,
    primaryweapontype       TEXT,
    primarysight            TEXT,
    primarygrip             TEXT,
    primaryunderbarrel      TEXT,
    primarybarrel           TEXT,
    secondaryweapon         TEXT,
    secondaryweapontype     TEXT,
    secondarysight          TEXT,
    secondarygrip           TEXT,
    secondaryunderbarrel    TEXT,
    secondarybarrel         TEXT,
    secondarygadget         TEXT
);

CREATE INDEX IF NOT EXISTS idx_rp_operator_id ON round_performance(operator_id);
CREATE INDEX IF NOT EXISTS idx_rp_map_id      ON round_performance(map_id);
CREATE INDEX IF NOT EXISTS idx_rp_skillrank   ON round_performance(skillrank);
CREATE INDEX IF NOT EXISTS idx_rp_haswon      ON round_performance(haswon);
CREATE INDEX IF NOT EXISTS idx_rp_matchid     ON round_performance(matchid);
CREATE INDEX IF NOT EXISTS idx_rp_gamemode    ON round_performance(gamemode);

-- Tracks which ranked-dump CSV files have been loaded into round_performance, so re-running
-- db/load.py (or bumping --ranked-files) skips files already ingested instead of re-inserting
-- them with no natural unique constraint to catch the duplicate (issue #111).
CREATE TABLE IF NOT EXISTS loaded_ranked_files (
    filename        TEXT PRIMARY KEY,          -- e.g. datadump_s5-000.csv
    row_count       INTEGER NOT NULL,
    loaded_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- v3.5: live r6data API integration (Phase 3.3)

-- Cached responses from the r6data live API, keyed by player + stat type.
-- A cache hit costs zero API calls; only a miss (or expired TTL) triggers a real request.
CREATE TABLE IF NOT EXISTS live_stats_cache (
    id          SERIAL PRIMARY KEY,
    username    TEXT NOT NULL,        -- lowercased, for case-insensitive matching
    platform    TEXT NOT NULL,        -- 'uplay' | 'psn' | 'xbl' | 'steam'
    stat_type   TEXT NOT NULL,        -- 'account_info' | 'stats' | 'operator_stats'
    raw_json    JSONB NOT NULL,
    fetched_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (username, platform, stat_type)
);

-- Tracks r6data API calls used against the free tier's three rate-limit tiers
-- (40/minute, 400/hour, 2500/day -- confirmed from the API's own X-RateLimit-* response
-- headers, not assumed). One row per (tier, time-bucket key), e.g.
-- ('minute', '2026-07-02T01:16'), ('hour', '2026-07-02T01'), ('day', '2026-07-02').
CREATE TABLE IF NOT EXISTS live_api_usage (
    bucket_key  TEXT PRIMARY KEY,
    calls_used  INTEGER NOT NULL DEFAULT 0,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- v3.12: match replay ingestion (Phase 3.5.5)

-- Tracks which local match-replay folders have been processed. Keyed by the folder's own
-- name (e.g. "Match-2026-07-01_21-43-55-32520") -- already a stable, unique identifier
-- assigned by the game itself, so no content hashing is needed.
CREATE TABLE IF NOT EXISTS ingested_replays (
    folder_name     TEXT PRIMARY KEY,
    status          TEXT NOT NULL,        -- 'success' | 'failed'
    match_id        TEXT,                 -- populated on successful upload
    processed_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Issue #116: the r6-rec-parser version a 'failed' folder failed under. Planning skips a
-- failed folder whose stamp matches the current parser version (same parser -> same
-- deterministic failure), and retries it automatically on a parser upgrade. NULL means
-- "retry next launch": pre-#116 failures, failures where recording itself died (issue #117),
-- and empty folders (deliberately unstamped -- their .rec files may simply not exist YET).
ALTER TABLE ingested_replays ADD COLUMN IF NOT EXISTS failed_parser_version TEXT;

-- One row per ingested match (not per round -- see replay_operator_round_stats for that).
CREATE TABLE IF NOT EXISTS replay_matches (
    match_id        TEXT PRIMARY KEY,
    played_at       TIMESTAMPTZ,
    map             TEXT,
    mode            TEXT,
    rounds_count    INTEGER,
    ingested_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- v3.18: match history routing. blue_score/orange_score are the match's final team scores --
-- present in the raw r6data replay response but never persisted until now. Populated for
-- future ingestions only; existing matches are not backfilled.
ALTER TABLE replay_matches ADD COLUMN IF NOT EXISTS blue_score INTEGER;
ALTER TABLE replay_matches ADD COLUMN IF NOT EXISTS orange_score INTEGER;

-- Match-detail replay derivation: the full raw r6data replay-upload response, persisted so
-- future derivation changes never again require re-uploading .rec files against the scarce
-- replay-upload quota. Populated for future ingestions only; existing matches are not backfilled.
ALTER TABLE replay_matches ADD COLUMN IF NOT EXISTS raw_response JSONB;

-- `mode` (above) is r6-rec-parser's gamemode.name -- the OBJECTIVE type (Bomb, SecureArea,
-- Hostage, or "QuickMatchBomb" for the casual bomb variant). It never encodes the matchmaking
-- playlist, so filtering by "ranked"/"standard"/etc against `mode` can never match anything
-- (confirmed bug: a player's real Ranked matches were being reported as not found). matchType
-- (r6-rec-parser/recparser/ids.py's MATCH_TYPES: QuickMatch, Ranked, CustomGameLocal,
-- CustomGameOnline, Standard, Unranked) is the correct field for that filter and is stored here
-- separately. Populated for future ingestions; existing rows are backfilled from raw_response by
-- scripts/backfill_match_type.py since raw_response already holds it for every row that has one.
ALTER TABLE replay_matches ADD COLUMN IF NOT EXISTS match_type TEXT;

-- One row per player per round. shot_accuracy_pct is NULL (not 0) when shots_fired is 0 --
-- "fired zero shots" is not the same as "fired shots and hit none".
CREATE TABLE IF NOT EXISTS replay_operator_round_stats (
    id                  BIGSERIAL PRIMARY KEY,
    match_id            TEXT NOT NULL REFERENCES replay_matches(match_id) ON DELETE CASCADE,
    round_number        INTEGER NOT NULL,
    username            TEXT NOT NULL,
    operator            TEXT,
    side                TEXT,             -- 'Attacker' or 'Defender'
    shots_fired         INTEGER NOT NULL,
    shots_hit           INTEGER NOT NULL,
    shot_accuracy_pct   NUMERIC(5,2),
    kills               INTEGER NOT NULL DEFAULT 0,
    deaths              INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_rors_match_id ON replay_operator_round_stats(match_id);
CREATE INDEX IF NOT EXISTS idx_rors_username ON replay_operator_round_stats(username);

-- Match-detail replay derivation: headshots/headshot_pct follow the same precompute-and-store
-- convention as the existing shot_accuracy_pct (NULL when shots_hit is 0, not 0 -- "landed zero
-- shots" is not the same as "landed shots, none to the head"). primary_weapon/secondary_weapon
-- are plain nullable TEXT (no undefined-denominator case, but also nothing to default to when
-- a round's loadout data is missing). is_clutch has no undefined-denominator case either, so it
-- gets a hard default (FALSE) rather than NULL.
ALTER TABLE replay_operator_round_stats ADD COLUMN IF NOT EXISTS headshots INTEGER NOT NULL DEFAULT 0;
ALTER TABLE replay_operator_round_stats ADD COLUMN IF NOT EXISTS headshot_pct NUMERIC(5,2);
ALTER TABLE replay_operator_round_stats ADD COLUMN IF NOT EXISTS primary_weapon TEXT;
ALTER TABLE replay_operator_round_stats ADD COLUMN IF NOT EXISTS secondary_weapon TEXT;
ALTER TABLE replay_operator_round_stats ADD COLUMN IF NOT EXISTS is_clutch BOOLEAN NOT NULL DEFAULT FALSE;
CREATE INDEX IF NOT EXISTS idx_rors_operator ON replay_operator_round_stats(operator);

-- One row per kill. first_shooter/winner are a DERIVED HEURISTIC (comparing shot timestamps),
-- not a value r6data provides directly -- see siege_coach_backend/data/replay_ingest.py's derive_engagements().
CREATE TABLE IF NOT EXISTS replay_engagements (
    id              BIGSERIAL PRIMARY KEY,
    match_id        TEXT NOT NULL REFERENCES replay_matches(match_id) ON DELETE CASCADE,
    round_number    INTEGER NOT NULL,
    player_a        TEXT NOT NULL,        -- the shooter who got the kill
    player_b        TEXT NOT NULL,        -- the victim
    first_shooter   TEXT,
    winner          TEXT,
    outcome         TEXT
);

CREATE INDEX IF NOT EXISTS idx_re_match_id ON replay_engagements(match_id);

-- Match-detail replay derivation: always FALSE this pass -- analysis.trades[]'s shape is
-- undocumented by r6data and unverified against any populated example (see GitHub issue #23).
ALTER TABLE replay_engagements ADD COLUMN IF NOT EXISTS is_trade BOOLEAN NOT NULL DEFAULT FALSE;

-- Issue #58 (kill re-derivation): which upstream parser produced the stored raw_response and
-- the derived rows. Stamped by ingestion and by scripts/rederive_replays.py; NULL for matches
-- never re-derived (each round in raw_response carries a top-level "parserVersion").
ALTER TABLE replay_matches ADD COLUMN IF NOT EXISTS parser_version TEXT;

-- Issue #58: parser-v1.0.0 shots/hits telemetry is provably missing for some player-rounds
-- (a player with a recorded kill but zero shots rows). For those rows the whole accuracy
-- family is NULL ("telemetry missing"), distinct from 0 ("genuinely fired nothing").
-- ALTER COLUMN ... DROP NOT NULL is idempotent, matching this file's re-runnable convention.
ALTER TABLE replay_operator_round_stats ALTER COLUMN shots_fired DROP NOT NULL;
ALTER TABLE replay_operator_round_stats ALTER COLUMN shots_hit DROP NOT NULL;
ALTER TABLE replay_operator_round_stats ALTER COLUMN headshots DROP NOT NULL;

-- Issue #58: whether the killing blow was a headshot, straight off the gameEvents kill flag.
-- NULL for legacy rows never re-derived (pre-v3.18 matches with no stored raw_response).
ALTER TABLE replay_engagements ADD COLUMN IF NOT EXISTS headshot BOOLEAN;

-- One row per (match_id, username): a per-player summary of one ingested match, joining match
-- metadata with an aggregate over that player's rounds. Backs get_match_history() in
-- siege_coach_backend/data/replay_ingest.py -- the view does the join/aggregation once; only that function
-- queries it (never exposed to LLM-generated SQL).
-- CREATE OR REPLACE VIEW can only append new output columns, not insert them mid-list --
-- match_type is appended at the end rather than next to `mode`, where it conceptually belongs.
CREATE OR REPLACE VIEW replay_match_player_summary AS
SELECT
    m.match_id,
    m.played_at,
    m.map,
    m.mode,
    m.blue_score,
    m.orange_score,
    r.username,
    COUNT(*) AS rounds_played,
    SUM(r.kills) AS kills,
    SUM(r.deaths) AS deaths,
    SUM(r.shots_fired) AS shots_fired,
    SUM(r.shots_hit) AS shots_hit,
    CASE WHEN SUM(r.shots_fired) > 0
         THEN ROUND(SUM(r.shots_hit)::numeric / SUM(r.shots_fired) * 100, 2)
         ELSE NULL END AS shot_accuracy_pct,
    m.match_type
FROM replay_matches m
JOIN replay_operator_round_stats r ON r.match_id = m.match_id
GROUP BY m.match_id, m.played_at, m.map, m.mode, m.blue_score, m.orange_score, r.username,
         m.match_type;

-- Issue #66 (r6-rec-parser ingestion): distinguishes which parser produced a match's rows.
-- parser_version alone is ambiguous between the two systems' version strings (r6data's are
-- like "r6-parser-1.0.0", r6-rec-parser's is bare "0.2.0") -- this column is explicit instead
-- of inferring source from string shape.
ALTER TABLE replay_matches ADD COLUMN IF NOT EXISTS source TEXT NOT NULL DEFAULT 'r6data';

-- Issue #66: kill timing/ordering for #60's future killfeed, and useful now for ordering.
-- CLOCK CAVEAT: r6-rec-parser's time_in_seconds is the countdown clock (matches r6-dissect);
-- r6data's is elapsed/count-up. Cross-source ordering must use kill_sequence, not raw time
-- deltas -- the two sources' time_in_seconds values are not directly comparable.
ALTER TABLE replay_engagements ADD COLUMN IF NOT EXISTS time_in_seconds NUMERIC;

-- Phase 2 RAG: pgvector embeddings of the hand-written schema chunks (scripts/embed_schema.py's
-- CHUNKS list) that schema_context.py retrieves against for the historical text-to-SQL path.
-- 1024 dims matches Voyage AI's voyage-3 model, used both here and for query-time embedding in
-- schema_context.py. scripts/embed_schema.py is the one-time populate/refresh script; nothing
-- else writes to this table.
CREATE TABLE IF NOT EXISTS schema_embeddings (
    id          SERIAL PRIMARY KEY,
    chunk_id    TEXT UNIQUE NOT NULL,
    content     TEXT NOT NULL,
    embedding   vector(1024)
);
ALTER TABLE replay_engagements ADD COLUMN IF NOT EXISTS kill_sequence INTEGER;

-- Every replay query filters on LOWER(username)/LOWER(player_a)/LOWER(player_b) (see
-- replay_ingest.py), never an exact match -- functional indexes so those predicates are
-- actually servable, replacing idx_rors_username's plain b-tree, which no query pattern in
-- this codebase ever hits (replay_ingest.py always wraps the column in LOWER()).
DROP INDEX IF EXISTS idx_rors_username;
CREATE INDEX IF NOT EXISTS idx_rors_username_lower ON replay_operator_round_stats(LOWER(username));
CREATE INDEX IF NOT EXISTS idx_re_player_a_lower ON replay_engagements(LOWER(player_a));
CREATE INDEX IF NOT EXISTS idx_re_player_b_lower ON replay_engagements(LOWER(player_b));

-- Issue #169: `map` (above) stored r6-rec-parser's raw output verbatim -- an internal map code
-- ("BorderY10", "ConsulateY7"), or a literal "Map(<numeric id>)" fallback string for ids missing
-- from recparser.ids.MAPS at parse time. Neither is a map name, and the weakest_map coaching
-- signal reads the column straight out, so users were told their weakest map was "BorderY10".
-- `map` now holds the resolved maps.name (raw parser output remains in raw_response), and map_id
-- carries the FK. map_id is NULL for real maps absent from the encyclopedia catalog -- the
-- retired Stadium 2020 is the only live example -- which keeps `map` readable without aliasing
-- it onto a different, similarly-named map. Existing rows are backfilled from raw_response by
-- scripts/backfill_replay_map.py.
ALTER TABLE replay_matches ADD COLUMN IF NOT EXISTS map_id INTEGER REFERENCES maps(id);
CREATE INDEX IF NOT EXISTS idx_rm_map_id ON replay_matches(map_id);

-- Issue #169: round_performance.skillrank could never join ranks.name. The two model different
-- granularities from different sources: `ranks` is r6data's per-VERSION list of rank DIVISIONS
-- (21 rows in v1-v3, 37 in v6 -- "Gold 3", with an MMR band), while skillrank comes from the
-- Season 5 ranked dump, which only ever recorded the bare TIER ("Gold"). The subdivision was
-- never in the source data, so nothing can be recovered by parsing.
--
-- A direct FK is impossible -- "Gold" identifies 3-5 ranks rows, not one -- and the string join
-- docs/schema.md used to imply is worse than a no-op: "Unranked" matches 6 ranks rows (one per
-- version) and "Diamond" 4 (the versions where Diamond was undivided), so it silently fans out
-- the only rows it appears to work for. rank_tiers is the missing shared entity: skillrank
-- references it by natural key, and each ranks division points at its parent tier.
--
-- The FK is on the existing TEXT column deliberately -- referencing a UNIQUE natural key gives
-- full referential integrity with no 4M-row rewrite, whose 18 MB payoff would not survive the
-- MVCC bloat of the UPDATE. Issue #170 owns swapping it for a 2-byte id, as one pass over all
-- 19 enum-like columns rather than a second rewrite for this one.
CREATE TABLE IF NOT EXISTS rank_tiers (
    id          SMALLSERIAL PRIMARY KEY,
    name        TEXT NOT NULL UNIQUE,
    sort_order  INTEGER            -- lowest min_mmr seen for the tier; Emerald sorts itself
);

ALTER TABLE ranks ADD COLUMN IF NOT EXISTS tier_id SMALLINT REFERENCES rank_tiers(id);

-- Guarded rather than unconditional: schema.sql must stay safe to run against a database whose
-- rank_tiers has not been seeded yet (db/load_encyclopedia_from_api.py::load_rank_tiers, or
-- scripts/backfill_rank_tiers.py). Once seeded, a later re-run adds the constraint.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'fk_rp_skillrank')
       AND EXISTS (SELECT 1 FROM rank_tiers)
       AND NOT EXISTS (
           SELECT 1 FROM round_performance rp
           LEFT JOIN rank_tiers rt ON rt.name = rp.skillrank
           WHERE rp.skillrank IS NOT NULL AND rt.name IS NULL
       )
    THEN
        ALTER TABLE round_performance
            ADD CONSTRAINT fk_rp_skillrank FOREIGN KEY (skillrank) REFERENCES rank_tiers(name);
    END IF;
END $$;
