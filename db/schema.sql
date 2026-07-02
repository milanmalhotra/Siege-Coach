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
