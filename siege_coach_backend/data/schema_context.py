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
* PLAYER-scoped columns vary from player to player inside one round: role, team, haswon,
  operator_id/operator_raw, the weapon/sight/grip/barrel columns, nbkills, isdead,
  clearancelevel, skillrank. ROUND-scoped columns are constant across a round:
  map_id/mapname_raw, gamemode, platform, dateid, objectivelocation, winrole, endroundreason.
* To select ONE side's PLAYER-ROWS -- for row counts, breakdowns by another column, or a metric
  already at player-row grain -- filter on role, the side that row's own player played. Do NOT
  use winrole to select a side: winrole names the round's winner and is identical on every row of
  the round, so it keeps both sides' players and roughly doubles the rows. Combine role with
  haswon for that side's wins or losses (role = 'Attacker' AND haswon = false is where attackers
  lost, whereas winrole = 'Defender' is every player-row of every defender-won round). This does
  not override the grain rules below: a SIDE's win rate under round-scoped filters is not computed
  by selecting one side's rows at all -- it deduplicates to one row per round and reads winrole as
  that round's winner.
* Win rate ABOUT or RESTRICTED TO a player-scoped column uses player-row grain, i.e. a plain
  COUNT(*) denominator:
      ROUND(100.0 * SUM(CASE WHEN haswon THEN 1 ELSE 0 END) / COUNT(*), 2)
  This includes a by-side split that is filtered by skillrank or clearancelevel: put the filter
  in the outer WHERE and GROUP BY rp.role. Such a filter selects a SUBPOPULATION rather than
  splitting each round in half, so the two sides are NOT expected to total 100% -- a sum above
  100 means players matching the filter outperform the average on both sides, which is a real
  finding, not an error to be engineered away.
* Win rate of a SIDE whose filters are ALL round-scoped must FIRST deduplicate to one row per
  round. Player-rows per round are uneven (1-5 per side, varying independently between the two
  sides), so a player-row COUNT(*) denominator weights each round by how many players were
  recorded on that side and inflates both sides to ~102% combined:
      WITH rounds AS (
          SELECT DISTINCT matchid, roundnumber, winrole FROM round_performance WHERE <filters>
      )
      SELECT ROUND(100.0 * SUM(CASE WHEN winrole = 'Attacker' THEN 1 ELSE 0 END)
                   / COUNT(*), 2) AS attacker_win_rate_pct
      FROM rounds
  Never mix the grains -- a winrole numerator over a player-row COUNT(*) denominator exceeds 100%.
  Never put a player-scoped filter inside the dedup CTE: that redefines the metric as "rounds
  containing at least one matching player on either side". Only a side's win rate under
  round-scoped filters is expected to total 100%. Plain row counts and breakdowns by reason are
  not win rates -- do not dedup them.
* Filter and match on the safename columns (operators.safename, maps.safename), never on the
  display name columns -- some display names contain spaces or non-ASCII characters, so a
  hand-written literal silently matches nothing.
* Recruit: the ranked data's generic-Recruit player-rounds are side-split across two operators
  rows, 'Recruit (Attacker)' (safename 'recruitattacker') and 'Recruit (Defender)'
  (safename 'recruitdefender') -- match recruit questions on those two safenames. The catalog's
  bare 'Recruit' row and the modern Striker/Sentry operators have zero round_performance rows.
""".strip()


def _get_voyage():
    global _voyage_client
    if _voyage_client is None:
        _voyage_client = voyageai.Client(api_key=os.getenv("VOYAGE_API_KEY"))
    return _voyage_client


# top_k was 4 while CHUNKS held 10 entries. Issue #151 split win_rate_calculation into a
# player-row-grain chunk and a side/round-grain chunk, taking CHUNKS to 11 without changing
# top_k -- so slot pressure rose by construction, and the two new win-rate chunks began
# displacing chunks that were doing real work. Measured fallout: "Who's the strongest operator?"
# pushed table_round_performance (the only chunk listing this table's columns) to rank 5, after
# which the LLM invented column names and the query failed outright; "...for Secure Area mode?"
# pushed game_notes (which lists the gamemode values) to rank 5 and the LLM guessed
# 'SecureArea' instead of 'SECURE_AREA', returning 0. In both cases the needed chunk sat at rank
# exactly 5, so 5 is the smallest value that fixes them. Tuning parameter, not an architecture
# change -- no ADR.
# NOTE: headroom is back to 0. With 11 chunks and top_k=5, adding a twelfth chunk (or materially
# growing an existing one) can evict a needed chunk again. Re-measure retrieval ranks when
# touching CHUNKS, don't assume.
def get_schema_context(question: str, top_k: int = 5) -> str:
    """Embed the question and retrieve the top-k most relevant schema chunks. Falls back to
    STATIC_SCHEMA_FALLBACK (full prompt-stuffing, no retrieval) if the Voyage embed call or the
    pgvector query fails, OR if the query succeeds but returns zero chunks (issue #118:
    schema_embeddings created but never populated) -- so a Voyage outage or an unseeded table
    degrades the historical path rather than crashing or blanking it."""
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

        # Issue #118: an existing-but-empty schema_embeddings table (schema.sql run,
        # embed_schema.py never run or failed midway) is not an exception -- the query
        # succeeds with zero rows. Without this guard the SQL model generates against an
        # empty schema prompt and the retry loop's Postgres errors never mention the cause.
        if not chunks:
            logger.warning(
                "get_schema_context: schema_embeddings returned no chunks (table empty? "
                "run scripts/embed_schema.py) -- falling back to static schema"
            )
            return STATIC_SCHEMA_FALLBACK

        return "\n\n".join(chunks)
    except Exception:
        logger.exception("get_schema_context: RAG retrieval failed, falling back to static schema")
        return STATIC_SCHEMA_FALLBACK
