"""
Builds the schema context injected into the prompt.
v1: returns the full schema as a static string (prompt-stuffing baseline).
v2 will replace this with pgvector retrieval.
"""

SCHEMA_DESCRIPTION = """
Database: siege_coach (PostgreSQL)
Season 5 (2017) historical ranked match data joined with encyclopedia reference data.

-- TABLES --

operators
  id, name, safename, realname, birthplace, age, date_of_birth,
  season_introduced, health (1-3), speed (1-3), unit, country_code,
  roles TEXT[], side ('attacker'|'defender')

weapons
  id, name, type, damage, fire_rate, ammo, max_ammo, difficulty, scopes, barrels, grips

operator_weapons  (junction table)
  operator_id -> operators.id
  weapon_id   -> weapons.id

maps
  id, name, safename, location, release_date, playlists, map_reworked

ranks
  id, name, min_mmr, max_mmr, version

seasons
  id, name, map, description, code (e.g. 'Y1S1'), start_date

round_performance  (one row = one player in one round, Season 5 ranked)
  id, dateid, platform, gamemode,
  mapname_raw (raw e.g. 'CLUB_HOUSE'), map_id -> maps.id,
  matchid, roundnumber, objectivelocation,
  winrole ('Attacker'|'Defender'), endroundreason, roundduration (seconds),
  clearancelevel, skillrank (e.g. 'Gold', 'Platinum', 'Diamond'),
  role ('Attacker'|'Defender'), team (1|2),
  haswon BOOLEAN,
  operator_raw (raw e.g. 'SWAT-CASTLE'), operator_id -> operators.id,
  nbkills, isdead BOOLEAN,
  primaryweapon, primaryweapontype, primarysight, primarygrip,
  primaryunderbarrel, primarybarrel,
  secondaryweapon, secondaryweapontype, secondarysight, secondarygrip,
  secondaryunderbarrel, secondarybarrel, secondarygadget

-- KEY RELATIONSHIPS --
* round_performance JOIN operators ON operator_id = operators.id
* round_performance JOIN maps ON map_id = maps.id
* operators JOIN operator_weapons JOIN weapons (many-to-many)

-- NOTES --
* round_performance data is from Season 5 (2017) — it is historical, not current.
* skillrank values: Copper, Bronze, Silver, Gold, Platinum, Diamond
* To get win rate: SUM(CASE WHEN haswon THEN 1 ELSE 0 END)::float / COUNT(*)
"""


def get_schema_context() -> str:
    """Return schema context to include in the agent prompt. v1: full static schema."""
    return SCHEMA_DESCRIPTION.strip()
