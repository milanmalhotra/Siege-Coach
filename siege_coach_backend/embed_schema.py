"""
One-time script: embed schema chunks and store in the schema_embeddings table.
Run once after setting up the DB, or whenever the schema description changes.

Usage: python agent/embed_schema.py
"""

import os
import psycopg2
import psycopg2.extras
import voyageai
from dotenv import load_dotenv

load_dotenv()

CHUNKS = [
    {
        "id": "table_operators",
        "content": (
            "Table: operators\n"
            "Stores reference data for each Rainbow Six Siege operator.\n"
            "Columns: id, name, safename, realname, birthplace, age, date_of_birth,\n"
            "  season_introduced, health (1-3), speed (1-3), unit, country_code,\n"
            "  roles TEXT[], side ('attacker'|'defender')\n"
            "Use this table to filter by operator name, side, health, speed, or role.\n"
            "When filtering or comparing by operator name (e.g. \"compare Ash and Thermite\"), always\n"
            "join round_performance to operators via operator_id and filter on operators.safename\n"
            "(e.g. 'jager', 'ash', 'thermite', 'mute') -- never filter directly on\n"
            "round_performance.operator_raw (raw dump format like 'FBI-ASH', not meant for direct\n"
            "filtering) or on operators.name as a literal string (names like Jager contain special\n"
            "characters -- e.g. an umlaut -- that can cause encoding mismatches in a generated literal).\n"
            "name is the display name (e.g. 'Ash'); safename is lowercase/ASCII-normalized for\n"
            "matching (e.g. 'ash'). Prefer name in SELECT output shown to the user; use safename\n"
            "only for internal filtering/joining -- the same name/safename convention as maps."
        ),
    },
    {
        "id": "table_weapons",
        "content": (
            "Table: weapons\n"
            "Stores reference data for each weapon in Rainbow Six Siege.\n"
            "Columns: id, name, type, damage, fire_rate, ammo, max_ammo, difficulty,\n"
            "  scopes, barrels, grips\n"
            "Use this table to get weapon stats or filter by weapon type.\n"
            "weapons.type values are space-separated, title case, singular: 'Assault Rifle',\n"
            "'Hand Cannon', 'Handgun', 'Light Machine Gun', 'Machine Pistol', 'Marksman Rifle',\n"
            "'Revolver', 'Shotgun', 'Slug Shotgun', 'Sniper Rifle', 'Submachine Gun' (note: the\n"
            "source data also has one misspelled value, 'Machine Pustol', alongside the correctly\n"
            "spelled 'Machine Pistol' -- both exist as real distinct values in this column).\n"
            "This is a DIFFERENT format from round_performance.primaryweapontype/secondaryweapontype,\n"
            "which use underscore-separated plurals (e.g. 'Light_Machine_Guns') -- do not mix the two."
        ),
    },
    {
        "id": "table_operator_weapons",
        "content": (
            "Table: operator_weapons (junction table)\n"
            "Links operators to their available weapons (many-to-many relationship).\n"
            "Columns: operator_id -> operators.id, weapon_id -> weapons.id\n"
            "Use this table to find which weapons an operator can use, or which operators\n"
            "use a specific weapon.\n"
            "Example join: operators o JOIN operator_weapons ow ON o.id = ow.operator_id\n"
            "              JOIN weapons w ON ow.weapon_id = w.id"
        ),
    },
    {
        "id": "table_maps",
        "content": (
            "Table: maps\n"
            "Stores reference data for each Rainbow Six Siege map.\n"
            "Columns: id, name, safename, location, release_date, playlists, map_reworked\n"
            "Use map_id FK to join with round_performance.\n"
            "Example safenames: 'clubhouse', 'bank', 'border', 'kafe'\n"
            "name is the display name (e.g. 'Chalet'); safename is lowercase/normalized for\n"
            "  matching (e.g. 'chalet'). Prefer name in SELECT output shown to the user;\n"
            "  use safename only for internal filtering/matching."
        ),
    },
    {
        "id": "table_ranks",
        "content": (
            "Table: ranks\n"
            "Stores rank tier definitions with MMR thresholds.\n"
            "Columns: id, name, min_mmr, max_mmr, version\n"
            "Rank names in order: Copper, Bronze, Silver, Gold, Platinum, Diamond"
        ),
    },
    {
        "id": "table_seasons",
        "content": (
            "Table: seasons\n"
            "Stores season metadata.\n"
            "Columns: id, name, map, description, code (e.g. 'Y1S1'), start_date\n"
            "Season codes follow the pattern Y[year]S[season], e.g. Y1S1, Y2S3."
        ),
    },
    {
        "id": "table_round_performance",
        "content": (
            "Table: round_performance\n"
            "The main fact table. One row = one player in one round, Season 5 (2017) ranked.\n"
            "Columns: id, dateid, platform, gamemode,\n"
            "  mapname_raw (raw map name e.g. 'CLUB_HOUSE'), map_id -> maps.id,\n"
            "  matchid, roundnumber, objectivelocation,\n"
            "  winrole ('Attacker'|'Defender'), endroundreason, roundduration (seconds),\n"
            "  clearancelevel, skillrank (e.g. 'Gold', 'Platinum', 'Diamond'),\n"
            "  role ('Attacker'|'Defender'), team (1|2),\n"
            "  haswon BOOLEAN,\n"
            "  operator_raw (raw e.g. 'SWAT-CASTLE'), operator_id -> operators.id,\n"
            "  nbkills (number of kills), isdead BOOLEAN,\n"
            "  primaryweapon, primaryweapontype, primarysight, primarygrip,\n"
            "  primaryunderbarrel, primarybarrel,\n"
            "  secondaryweapon, secondaryweapontype, secondarysight, secondarygrip,\n"
            "  secondaryunderbarrel, secondarybarrel, secondarygadget\n"
            "Use this table for performance stats, kill counts, win rates, and match data.\n"
            "round_performance.primaryweapontype and secondaryweapontype (NOT the separate\n"
            "weapons.type column, which uses different formatting) use underscore-separated\n"
            "plural values: 'Assault_Rifles', 'Light_Machine_Guns', 'Marksman_Rifles', 'Shield',\n"
            "'Shotguns', 'Submachine_Guns' -- NOT space-separated (e.g. NOT 'Light Machine Gun')."
        ),
    },
    {
        "id": "relationships",
        "content": (
            "Key table relationships:\n"
            "- round_performance JOIN operators ON round_performance.operator_id = operators.id\n"
            "- round_performance JOIN maps ON round_performance.map_id = maps.id\n"
            "- operators JOIN operator_weapons ON operators.id = operator_weapons.operator_id\n"
            "- operator_weapons JOIN weapons ON operator_weapons.weapon_id = weapons.id\n"
            "To get operator weapons: JOIN operators, operator_weapons, and weapons together."
        ),
    },
    {
        "id": "win_rate_calculation",
        "content": (
            "How to calculate win rate:\n"
            "Win rate as decimal: SUM(CASE WHEN haswon THEN 1 ELSE 0 END)::float / COUNT(*)\n"
            "Win rate as percentage: ROUND(100.0 * SUM(CASE WHEN haswon THEN 1 ELSE 0 END) / COUNT(*), 2)\n"
            "haswon is a BOOLEAN column in round_performance.\n"
            "Each row is one player in one round — COUNT(*) counts player-rounds, not unique rounds.\n"
            "role vs winrole — do not confuse these: role is which side THIS row's player played\n"
            "  that round; winrole is which side WON that round (the same value repeated across\n"
            "  every player-row of that round). To compute a win rate for a specific role (e.g.\n"
            "  \"defender win rate\"), filter WHERE role = '<role>' and aggregate haswon over those\n"
            "  rows with plain COUNT(*) as the denominator. Do NOT filter or count using winrole\n"
            "  instead of role, and do NOT use COUNT(DISTINCT matchid, roundnumber) as the\n"
            "  denominator — mixing a winrole-based numerator with a round-level denominator\n"
            "  double-counts rows and produces win rates over 100%."
        ),
    },
    {
        "id": "game_notes",
        "content": (
            "Game data notes:\n"
            "- Data is from Season 5 (2017) — historical, not current meta.\n"
            "- skillrank values in order: Copper, Bronze, Silver, Gold, Platinum, Diamond\n"
            "- role values: 'Attacker' or 'Defender' (capitalized)\n"
            "- winrole: which role won that round ('Attacker' or 'Defender')\n"
            "- platform values: 'PC', 'PS4', 'XONE'\n"
            "- gamemode values: 'BOMB', 'HOSTAGE', 'SECURE_AREA'"
        ),
    },
]


def get_conn():
    url = os.getenv("DATABASE_URL", "postgresql://localhost/siege_coach")
    return psycopg2.connect(url)


def main():
    client = voyageai.Client(api_key=os.getenv("VOYAGE_API_KEY"))

    texts = [c["content"] for c in CHUNKS]
    print(f"Embedding {len(texts)} chunks via Voyage AI...")
    result = client.embed(texts, model="voyage-3", input_type="document")
    embeddings = result.embeddings
    dim = len(embeddings[0])
    print(f"Done. Dimension: {dim}")

    conn = get_conn()
    cur = conn.cursor()

    cur.execute(f"""
        CREATE TABLE IF NOT EXISTS schema_embeddings (
            id SERIAL PRIMARY KEY,
            chunk_id TEXT UNIQUE NOT NULL,
            content TEXT NOT NULL,
            embedding vector({dim})
        )
    """)

    rows = [
        (chunk["id"], chunk["content"], embeddings[i])
        for i, chunk in enumerate(CHUNKS)
    ]
    psycopg2.extras.execute_values(
        cur,
        """
        INSERT INTO schema_embeddings (chunk_id, content, embedding)
        VALUES %s
        ON CONFLICT (chunk_id) DO UPDATE
            SET content = EXCLUDED.content,
                embedding = EXCLUDED.embedding
        """,
        rows,
        template="(%s, %s, %s::vector)",
    )

    conn.commit()
    cur.close()
    conn.close()
    print(f"Stored {len(rows)} chunks in schema_embeddings.")


if __name__ == "__main__":
    main()
