-- siege-coach schema
-- run once before loading data:
--   psql siege_coach < db/schema.sql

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

-- Issue #170: the Season 5 ranked dump's 19 enum-like TEXT columns are normalized into SMALLINT
-- foreign keys against the small lookup tables below. As stored TEXT they were 614 MB of a
-- 1341 MB heap; the rebuild took the table from 1673 MB to 840 MB total (-50%).
--
-- `round_performance` is a VIEW (further down) that reproduces every original column name by
-- joining these back. That is load-bearing, not cosmetic: those column names are documented to
-- the LLM in siege_coach_backend/data/schema_chunks.py and appear throughout eval/cases.json, so
-- LLM-generated SQL has to keep working verbatim. Postgres eliminates a LEFT JOIN to a unique key
-- when the column isn't referenced, so queries that don't touch these columns pay nothing.
--
-- Primary/secondary pairs share a lookup where they share a domain (barrels overlap 7 of 8 values,
-- sights 5 of 7, sides are identical). skillrank uses rank_tiers from issue #169.
-- rank_tiers (issue #169) is one of these lookups and is defined here rather than with `ranks`
-- further down, because round_performance_data references it. sort_order is the lowest min_mmr
-- seen for the tier, so Emerald sorts itself between Platinum and Diamond.
CREATE TABLE IF NOT EXISTS rank_tiers (
    id          SMALLSERIAL PRIMARY KEY,
    name        TEXT NOT NULL UNIQUE,
    sort_order  INTEGER
);

CREATE TABLE IF NOT EXISTS rp_weapons           (id SMALLSERIAL PRIMARY KEY, name TEXT NOT NULL UNIQUE);
CREATE TABLE IF NOT EXISTS rp_weapon_types      (id SMALLSERIAL PRIMARY KEY, name TEXT NOT NULL UNIQUE);
CREATE TABLE IF NOT EXISTS rp_sights            (id SMALLSERIAL PRIMARY KEY, name TEXT NOT NULL UNIQUE);
CREATE TABLE IF NOT EXISTS rp_grips             (id SMALLSERIAL PRIMARY KEY, name TEXT NOT NULL UNIQUE);
CREATE TABLE IF NOT EXISTS rp_underbarrels      (id SMALLSERIAL PRIMARY KEY, name TEXT NOT NULL UNIQUE);
CREATE TABLE IF NOT EXISTS rp_barrels           (id SMALLSERIAL PRIMARY KEY, name TEXT NOT NULL UNIQUE);
CREATE TABLE IF NOT EXISTS rp_sides             (id SMALLSERIAL PRIMARY KEY, name TEXT NOT NULL UNIQUE);
CREATE TABLE IF NOT EXISTS rp_gadgets           (id SMALLSERIAL PRIMARY KEY, name TEXT NOT NULL UNIQUE);
CREATE TABLE IF NOT EXISTS rp_gamemodes         (id SMALLSERIAL PRIMARY KEY, name TEXT NOT NULL UNIQUE);
CREATE TABLE IF NOT EXISTS rp_platforms         (id SMALLSERIAL PRIMARY KEY, name TEXT NOT NULL UNIQUE);
CREATE TABLE IF NOT EXISTS rp_end_round_reasons (id SMALLSERIAL PRIMARY KEY, name TEXT NOT NULL UNIQUE);

-- Nullable link to the real weapons encyclopedia, populated where a name resolves (60 of 62).
-- 'Shield' has no encyclopedia row at all and 'HK417' does not match by name; both are left NULL
-- rather than aliased onto a near-neighbour -- the same refusal-to-guess as issue #169's
-- Stadium 2020.
ALTER TABLE rp_weapons ADD COLUMN IF NOT EXISTS weapon_id INTEGER REFERENCES weapons(id);

-- One row = one player in one round of the Season 5 ranked dataset.
CREATE TABLE IF NOT EXISTS round_performance_data (
    id                       BIGSERIAL PRIMARY KEY,
    dateid                   INTEGER,
    mapname_raw              TEXT,              -- original CSV value e.g. CLUB_HOUSE
    map_id                   INTEGER REFERENCES maps(id),
    matchid                  BIGINT,
    roundnumber              INTEGER,
    objectivelocation        TEXT,
    roundduration            INTEGER,           -- seconds
    clearancelevel           INTEGER,
    team                     INTEGER,
    haswon                   BOOLEAN,
    operator_raw             TEXT,              -- original CSV value e.g. SWAT-CASTLE
    operator_id              INTEGER REFERENCES operators(id),
    nbkills                  INTEGER,
    isdead                   BOOLEAN,
    platform_id              SMALLINT REFERENCES rp_platforms(id),
    gamemode_id              SMALLINT REFERENCES rp_gamemodes(id),
    winrole_id               SMALLINT REFERENCES rp_sides(id),
    role_id                  SMALLINT REFERENCES rp_sides(id),
    endroundreason_id        SMALLINT REFERENCES rp_end_round_reasons(id),
    skillrank_id             SMALLINT REFERENCES rank_tiers(id),
    primaryweapon_id         SMALLINT REFERENCES rp_weapons(id),
    primaryweapontype_id     SMALLINT REFERENCES rp_weapon_types(id),
    primarysight_id          SMALLINT REFERENCES rp_sights(id),
    primarygrip_id           SMALLINT REFERENCES rp_grips(id),
    primaryunderbarrel_id    SMALLINT REFERENCES rp_underbarrels(id),
    primarybarrel_id         SMALLINT REFERENCES rp_barrels(id),
    secondaryweapon_id       SMALLINT REFERENCES rp_weapons(id),
    secondaryweapontype_id   SMALLINT REFERENCES rp_weapon_types(id),
    secondarysight_id        SMALLINT REFERENCES rp_sights(id),
    secondarygrip_id         SMALLINT REFERENCES rp_grips(id),
    secondaryunderbarrel_id  SMALLINT REFERENCES rp_underbarrels(id),
    secondarybarrel_id       SMALLINT REFERENCES rp_barrels(id),
    secondarygadget_id       SMALLINT REFERENCES rp_gadgets(id)
);

CREATE INDEX IF NOT EXISTS idx_rpd_operator_id ON round_performance_data(operator_id);
CREATE INDEX IF NOT EXISTS idx_rpd_map_id      ON round_performance_data(map_id);
CREATE INDEX IF NOT EXISTS idx_rpd_skillrank   ON round_performance_data(skillrank_id);
CREATE INDEX IF NOT EXISTS idx_rpd_matchid     ON round_performance_data(matchid);
CREATE INDEX IF NOT EXISTS idx_rpd_gamemode    ON round_performance_data(gamemode_id);
-- No index on haswon: it is 49/51 selectivity and the planner chose a Seq Scan over the old
-- idx_rp_haswon for every representative query shape (issue #170). Win-rate queries aggregate it
-- via SUM(CASE WHEN ...) over rows already narrowed by an indexed predicate.

-- The public interface. Reproduces the pre-#170 column set and order exactly, so every existing
-- query -- including LLM-generated SQL -- is unaffected. The agent role is granted SELECT on this
-- view only, never on round_performance_data, so generated SQL cannot reach the _id columns.
-- NOTE: db/setup_agent_role.py must be re-run after the rebuild -- the grant lived on the old
-- table, and the view is a different object.
CREATE OR REPLACE VIEW round_performance AS
SELECT rp.id, rp.dateid, pl.name AS platform, gm.name AS gamemode, rp.mapname_raw, rp.map_id,
       rp.matchid, rp.roundnumber, rp.objectivelocation, wr.name AS winrole,
       er.name AS endroundreason, rp.roundduration, rp.clearancelevel, rt.name AS skillrank,
       ro.name AS role, rp.team, rp.haswon, rp.operator_raw, rp.operator_id, rp.nbkills,
       rp.isdead,
       pw.name AS primaryweapon, pwt.name AS primaryweapontype, ps.name AS primarysight,
       pg.name AS primarygrip, pu.name AS primaryunderbarrel, pb.name AS primarybarrel,
       sw.name AS secondaryweapon, swt.name AS secondaryweapontype, ss.name AS secondarysight,
       sg.name AS secondarygrip, su.name AS secondaryunderbarrel, sb.name AS secondarybarrel,
       sga.name AS secondarygadget
FROM round_performance_data rp
LEFT JOIN rp_platforms          pl  ON pl.id  = rp.platform_id
LEFT JOIN rp_gamemodes          gm  ON gm.id  = rp.gamemode_id
LEFT JOIN rp_sides              wr  ON wr.id  = rp.winrole_id
LEFT JOIN rp_sides              ro  ON ro.id  = rp.role_id
LEFT JOIN rp_end_round_reasons  er  ON er.id  = rp.endroundreason_id
LEFT JOIN rank_tiers            rt  ON rt.id  = rp.skillrank_id
LEFT JOIN rp_weapons            pw  ON pw.id  = rp.primaryweapon_id
LEFT JOIN rp_weapon_types       pwt ON pwt.id = rp.primaryweapontype_id
LEFT JOIN rp_sights             ps  ON ps.id  = rp.primarysight_id
LEFT JOIN rp_grips              pg  ON pg.id  = rp.primarygrip_id
LEFT JOIN rp_underbarrels       pu  ON pu.id  = rp.primaryunderbarrel_id
LEFT JOIN rp_barrels            pb  ON pb.id  = rp.primarybarrel_id
LEFT JOIN rp_weapons            sw  ON sw.id  = rp.secondaryweapon_id
LEFT JOIN rp_weapon_types       swt ON swt.id = rp.secondaryweapontype_id
LEFT JOIN rp_sights             ss  ON ss.id  = rp.secondarysight_id
LEFT JOIN rp_grips              sg  ON sg.id  = rp.secondarygrip_id
LEFT JOIN rp_underbarrels       su  ON su.id  = rp.secondaryunderbarrel_id
LEFT JOIN rp_barrels            sb  ON sb.id  = rp.secondarybarrel_id
LEFT JOIN rp_gadgets            sga ON sga.id = rp.secondarygadget_id;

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
-- (40/minute, 200/hour, 400/day -- confirmed from the API's own X-RateLimit-* response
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

-- v3.18: match history routing. blue_score/orange_score are the match's final team scores.
-- blue_score is the recording player's team ("YOUR TEAM" in r6-rec-parser's vocabulary),
-- orange_score the opposing team; both come from the LAST round's teams[].score.
-- NOTE: despite this comment's original claim that they were "populated for future ingestions",
-- the insert never actually carried them, so every row was NULL until v3.56 (issue #177) added
-- them to the ingest path and backfilled existing matches via rederive_stored_matches().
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

-- Match-detail replay derivation: headshots counts headshot KILLS off the same kill feed as
-- `kills`, so it is never greater than `kills`. headshot_pct follows the same
-- precompute-and-store convention as the existing shot_accuracy_pct (NULL when shots_hit is 0,
-- not 0 -- "landed zero shots" is not the same as "landed shots, none to the head"), but its
-- numerator is that kill-feed count against a shots_hit denominator from hits telemetry, so it
-- can exceed 100, and nothing reads it. primary_weapon/secondary_weapon are plain nullable TEXT
-- (no undefined-denominator case, but also nothing to default to when a round's loadout data is
-- missing). is_clutch has no undefined-denominator case either, so it gets a hard default
-- (FALSE) rather than NULL.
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
-- headshots stays nullable only for rows derived before it moved to the kill feed; the
-- derivation no longer emits NULL for it, since the kill feed is present whenever kills is.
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
    m.match_type,
    -- SUM skips NULLs, so shots/hits cover only the rounds carrying shot data while kills
    -- cover every round. Without this count a match reads as "108 shots, 1 hit, 2 kills".
    -- Appended last because CREATE OR REPLACE VIEW cannot insert a column mid-list.
    COUNT(r.shots_fired) AS rounds_with_shot_data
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

-- Phase 2 RAG: Voyage embeddings of the hand-written schema chunks (schema_chunks.CHUNKS) that
-- schema_context.py retrieves against for the historical text-to-SQL path. Stored as a plain
-- float array: similarity is computed in-process over the dozen rows, so no vector extension
-- is required (ADR-0017). scripts/embed_schema.py is the one-time populate/refresh script;
-- nothing else writes to this table.
CREATE TABLE IF NOT EXISTS schema_embeddings (
    id          SERIAL PRIMARY KEY,
    chunk_id    TEXT UNIQUE NOT NULL,
    content     TEXT NOT NULL,
    embedding   DOUBLE PRECISION[]
);
-- Databases created before ADR-0017 hold a pgvector vector(1024) column; convert in place.
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_name = 'schema_embeddings' AND column_name = 'embedding' AND udt_name = 'vector'
    ) THEN
        ALTER TABLE schema_embeddings
            ALTER COLUMN embedding TYPE DOUBLE PRECISION[] USING embedding::real[]::double precision[];
    END IF;
END $$;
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
-- rank_tiers itself is created further up, alongside the other round_performance lookups, because
-- round_performance_data references it.
ALTER TABLE ranks ADD COLUMN IF NOT EXISTS tier_id SMALLINT REFERENCES rank_tiers(id);

-- ISSUE #170 SUPERSEDES #169's natural-key FK here. #169 attached
-- `FOREIGN KEY (skillrank) REFERENCES rank_tiers(name)` to the TEXT column deliberately, to get
-- referential integrity without a 4M-row rewrite (ADR-0012). #170's rebuild made that rewrite
-- worthwhile for all 19 enum-like columns at once, so skillrank is now skillrank_id SMALLINT with
-- a conventional surrogate FK declared on round_performance_data above. ADR-0012's "the id swap
-- is deferred to #170" consequence is discharged; see ADR-0013.

-- Rank-at-match-time enrichment (design: 2026-08-03, ADR-0014). One row per (match, player) --
-- rank is a fact about a specific match, not a mutable property of a player, so this is a
-- separate table rather than a column on replay_operator_round_stats (which is per-ROUND, not
-- per-match -- storing it there would duplicate the same value across every round). NULL means
-- "not yet resolved" (never attempted, or a resolution attempt that couldn't find a matching
-- history snapshot) -- see rank_resolved_at. Once rank_resolved_at is set, the row is immutable
-- history: a later enrichment pass must never overwrite it (enforced by the upsert's WHERE
-- clause in rank_enrichment.py, not by a DB constraint). Resolution picks the earliest r6data
-- snapshot AT OR AFTER played_at, so rank_points_at_match is the rank the player ended up at
-- once the match's result was applied -- NOT the rank they carried INTO the match.
CREATE TABLE IF NOT EXISTS replay_player_ranks (
    id                      BIGSERIAL PRIMARY KEY,
    match_id                TEXT NOT NULL REFERENCES replay_matches(match_id) ON DELETE CASCADE,
    username                TEXT NOT NULL,
    rank_name_at_match      TEXT,
    rank_points_at_match    INTEGER,
    rank_color_at_match     TEXT,
    rank_resolved_at        TIMESTAMPTZ,
    UNIQUE (match_id, username)
);
CREATE INDEX IF NOT EXISTS idx_rpr_match_id ON replay_player_ranks(match_id);
CREATE INDEX IF NOT EXISTS idx_rpr_username_lower ON replay_player_ranks(LOWER(username));

-- Rank enrichment quota hardening (issues #185, #186). Tracks per-player fetch failures so a
-- player who will never resolve (wrong platform, private profile, deleted account) isn't
-- re-fetched from r6data on every single sweep -- see enrich_ranks()'s use of this table in
-- siege_coach_backend/data/rank_enrichment.py. A row's absence means "no known recent failure",
-- not "definitely resolvable" -- a fresh player who has simply never been attempted also has no
-- row here.
CREATE TABLE IF NOT EXISTS rank_lookup_failures (
    username    TEXT PRIMARY KEY,
    failed_at   TIMESTAMPTZ NOT NULL
);

-- Each operator's unique ability -- scraped from ubisoft.com's public per-operator pages by
-- db/load_operator_abilities.py. One row per operator with a published Unique Ability section;
-- the three Recruit rows in `operators` have no single unique ability (a selectable secondary
-- gadget instead) and are intentionally absent here. icon_filename is the basename of the
-- downloaded icon under siege_coach_frontend/resources/abilities, named by the operator's
-- safename with non-alphanumeric characters stripped -- the same convention
-- src/utils/iconNames.js uses for the existing operator/weapon icon sets.
CREATE TABLE IF NOT EXISTS operator_abilities (
    operator_id     INTEGER PRIMARY KEY REFERENCES operators(id) ON DELETE CASCADE,
    ability_name    TEXT NOT NULL,
    icon_filename   TEXT,
    source_url      TEXT,
    scraped_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Every Gadget and Unique Ability item each operator carries, scraped from the same public
-- ubisoft.com pages by db/load_operator_gadgets.py. Several rows per operator, so the key is
-- (operator_id, gadget_name) rather than operator_id alone.
--
-- This overlaps operator_abilities on purpose and does not replace it. operator_abilities
-- answers "what is THIS operator's ability" and keys its icons by operator; this table backs
-- the kill feed, which starts from an item name with no operator attached (r6-rec-parser's
-- kill `cause`) and so needs icons keyed by item. Unique-ability items are included here for
-- exactly that reason -- the parser makes no gadget/ability distinction, and 55 of its 95
-- gadget names are ability items.
--
-- icon_filename is shared by every operator carrying the same item (Barbed Wire, Bulletproof
-- Camera and friends recur across dozens), and is the item name with non-alphanumerics
-- stripped, matching src/utils/iconNames.js so the frontend resolves a cause name to a file
-- with no lookup table.
CREATE TABLE IF NOT EXISTS operator_gadgets (
    operator_id     INTEGER NOT NULL REFERENCES operators(id) ON DELETE CASCADE,
    gadget_name     TEXT NOT NULL,
    icon_filename   TEXT,
    source_url      TEXT,
    scraped_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (operator_id, gadget_name)
);

-- Which first-run seed this database holds, so a later release carrying a corrected seed can
-- tell that it needs to restore again. Deliberately lives here and not in the data directory's
-- config.json: a stamp beside pgdata would survive pgdata being deleted and then claim a blank
-- database was already seeded. One row, pinned by the CHECK. Per-machine state, so
-- build_seed_dump.py excludes it -- shipping it would overwrite the value the restore just
-- wrote with the building machine's.
CREATE TABLE IF NOT EXISTS seed_state (
    id              BOOLEAN PRIMARY KEY DEFAULT TRUE CHECK (id),
    seed_created_at TEXT NOT NULL,
    restored_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- One row per burst of fire, derived at ingest from r6-rec-parser's shotRays (one entry per
-- bullet, geometric shooter attribution). Metrics are in degrees, in the shooter's own frame.
-- Bullet counts are as recovered by the parser, not exact; nothing downstream may derive a
-- rate of fire or magazine fraction from them. Single-bullet rows are taps: stored, but
-- excluded from every drift and spread average. Never exposed to LLM-generated SQL.
CREATE TABLE IF NOT EXISTS replay_shot_bursts (
    id                    BIGSERIAL PRIMARY KEY,
    match_id              TEXT NOT NULL REFERENCES replay_matches(match_id) ON DELETE CASCADE,
    round_number          INTEGER NOT NULL,
    username              TEXT NOT NULL,
    side                  TEXT,
    operator              TEXT,
    weapon                TEXT,             -- loadout primary; the ray does not say which gun fired
    started_at_secs       NUMERIC(7,3),     -- countdown clock
    shots                 INTEGER NOT NULL,
    duration_secs         NUMERIC(6,3),
    first_pitch_deg       NUMERIC(6,2),
    vertical_drift_deg    NUMERIC(6,2),
    horizontal_drift_deg  NUMERIC(6,2),
    peak_vertical_deg     NUMERIC(6,2),
    spread_deg            NUMERIC(6,2),
    kills_in_burst        INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_rsb_match_id ON replay_shot_bursts(match_id);
CREATE INDEX IF NOT EXISTS idx_rsb_username_match ON replay_shot_bursts(LOWER(username), match_id);

-- Per-bullet aim path as [[dyaw, dpitch], ...] degrees from the burst's first bullet; a third
-- element per entry is reserved for a hit flag once the parser links rays to hits.
ALTER TABLE replay_shot_bursts ADD COLUMN IF NOT EXISTS path JSONB;

-- Per-round recoil aggregates. NULL means no shotRays for this player-round (a match parsed
-- before the parser emitted them, or a player with no position trace to attribute against),
-- distinct from 0. ray_coverage_pct is per round, not per player: attributed rays over all rays.
ALTER TABLE replay_operator_round_stats ADD COLUMN IF NOT EXISTS bursts INTEGER;
ALTER TABLE replay_operator_round_stats ADD COLUMN IF NOT EXISTS avg_vertical_drift_deg NUMERIC(6,2);
-- Signed mean says which way the muzzle tends to go; the abs mean is the size of the drift and is
-- what the trend runs on, since a +3 and a -3 burst cancel to 0 in the signed mean.
ALTER TABLE replay_operator_round_stats ADD COLUMN IF NOT EXISTS avg_abs_vertical_drift_deg NUMERIC(6,2);
ALTER TABLE replay_operator_round_stats ADD COLUMN IF NOT EXISTS avg_spread_deg NUMERIC(6,2);
ALTER TABLE replay_operator_round_stats ADD COLUMN IF NOT EXISTS median_first_pitch_deg NUMERIC(6,2);
ALTER TABLE replay_operator_round_stats ADD COLUMN IF NOT EXISTS tap_ratio NUMERIC(5,4);
ALTER TABLE replay_operator_round_stats ADD COLUMN IF NOT EXISTS ray_coverage_pct NUMERIC(5,2);

-- Issue #308: what each kill was actually made with -- weapon, gadget, ability or melee -- from
-- the Kill event's own `cause`, which is independent of the round's loadout. Roughly half of
-- kills carry a decodable cause; the rest fall back to the killer's primary weapon and set
-- kill_cause_confirmed FALSE. Any weapon-kill count MUST filter on that flag. Counting the
-- fallback as fact reproduces issue #302's misattribution, where a weapon someone merely
-- carried was credited with their kills. NULL cause means neither a decoded cause nor a
-- loadout was available.
ALTER TABLE replay_engagements ADD COLUMN IF NOT EXISTS kill_cause TEXT;
ALTER TABLE replay_engagements ADD COLUMN IF NOT EXISTS kill_cause_confirmed BOOLEAN;
