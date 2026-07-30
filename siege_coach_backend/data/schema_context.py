"""
Builds the schema context injected into the prompt.
v1: returned the full schema as a static string (prompt-stuffing baseline).
v2: embeds the question via Voyage AI and retrieves the top-k relevant schema chunks.
"""

import logging
import os
import voyageai
from dotenv import load_dotenv

from siege_coach_backend.data.connection import get_conn

load_dotenv()

logger = logging.getLogger(__name__)

_voyage_client = None

# v1's static prompt-stuffing baseline, kept as a fallback for when the RAG retrieval path
# (Voyage embed call or the pgvector query) fails -- a missing VOYAGE_API_KEY or a Voyage outage
# would otherwise take down the entire historical text-to-SQL path with a raw exception. Covers
# the same tables scripts/embed_schema.py's CHUNKS documents; keep both in sync.
STATIC_SCHEMA_FALLBACK = """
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
* round_performance data is from Season 5 (2017) -- it is historical, not current.
* skillrank values: Copper, Bronze, Silver, Gold, Platinum, Diamond
* haswon is always equal to (role = winrole). role is the side this row's player played;
  winrole is the side that WON that round (repeated on every player-row of the round).
* Win rate of an OPERATOR / weapon / clearancelevel / skillrank -- anything that varies
  player-by-player within a round -- uses player-row grain, i.e. a plain COUNT(*) denominator:
      ROUND(100.0 * SUM(CASE WHEN haswon THEN 1 ELSE 0 END) / COUNT(*), 2)
* Win rate of a SIDE (attacker vs defender, attack-side/defense-side) must FIRST deduplicate
  to one row per round. Player-rows per round are uneven (1-5 per side, varying independently
  between the two sides), so a player-row COUNT(*) denominator weights each round by how many
  players were recorded on that side and inflates both sides to ~102% combined:
      WITH rounds AS (
          SELECT DISTINCT matchid, roundnumber, winrole FROM round_performance WHERE <filters>
      )
      SELECT ROUND(100.0 * SUM(CASE WHEN winrole = 'Attacker' THEN 1 ELSE 0 END)
                   / COUNT(*), 2) AS attacker_win_rate_pct
      FROM rounds
  Never mix the grains -- a winrole numerator over a player-row COUNT(*) denominator exceeds 100%.
  Apply the round dedup only to a side's win rate, not to operator/weapon win rates and not to
  plain row counts (e.g. the most common endroundreason), which are not win rates at all.
* Filter and match on the safename columns (operators.safename, maps.safename), never on the
  display name columns -- display names contain spaces and non-ASCII characters that a
  hand-written literal will silently fail to match (maps.name is 'Clubhouse', not 'Club House';
  operators.name is 'Jager' with an umlaut).
""".strip()


def _get_voyage():
    global _voyage_client
    if _voyage_client is None:
        _voyage_client = voyageai.Client(api_key=os.getenv("VOYAGE_API_KEY"))
    return _voyage_client


def get_schema_context(question: str, top_k: int = 4) -> str:
    """Embed the question and retrieve the top-k most relevant schema chunks. Falls back to
    STATIC_SCHEMA_FALLBACK (full prompt-stuffing, no retrieval) if the Voyage embed call or the
    pgvector query fails, so a Voyage outage degrades the historical path rather than crashing
    it -- the v1 baseline this replaced would still have worked in that scenario."""
    try:
        client = _get_voyage()
        result = client.embed([question], model="voyage-3", input_type="query")
        q_vec = result.embeddings[0]

        conn = get_conn()
        try:
            cur = conn.cursor()
            cur.execute(
                """
                SELECT content
                FROM schema_embeddings
                ORDER BY embedding <=> %s::vector
                LIMIT %s
                """,
                (q_vec, top_k),
            )
            chunks = [row[0] for row in cur.fetchall()]
        finally:
            conn.close()

        return "\n\n".join(chunks)
    except Exception:
        logger.exception("get_schema_context: RAG retrieval failed, falling back to static schema")
        return STATIC_SCHEMA_FALLBACK
