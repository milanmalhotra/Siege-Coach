"""
The schema-description chunks: the ONE source of truth for what the SQL model knows about
the database (issue #124). Two consumers:

- scripts/embed_schema.py embeds each chunk via Voyage and stores them in schema_embeddings
  (the RAG retrieval path). Re-run it whenever a chunk changes.
- data/schema_context.py derives STATIC_SCHEMA_FALLBACK from the full list at import time
  (the no-retrieval fallback path), so the fallback can never drift behind the chunks again.

Retrieval pressure warning (see get_schema_context()): top_k is 5 against 12 chunks, so
headroom is already negative -- adding a chunk or materially growing one can evict a needed
chunk on real questions. Re-measure retrieval ranks when touching this list, don't assume.
eval/retrieval_cases.json (issue #17) asserts specific chunks stay retrievable for pinned
questions; run eval/run_retrieval_eval.py after any change here.
"""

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
            "only for internal filtering/joining -- the same name/safename convention as maps.\n"
            "Recruit: the 2017 ranked data's generic-Recruit player-rounds are side-split across\n"
            "two rows, 'Recruit (Attacker)' (safename 'recruitattacker') and 'Recruit (Defender)'\n"
            "(safename 'recruitdefender') -- match recruit questions on those two safenames\n"
            "(safename LIKE 'recruit%' also works). The catalog's bare 'Recruit' row and the\n"
            "modern Striker/Sentry operators have zero round_performance rows."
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
            "These are ALL 29 safenames -- filter with one of these literals exactly, never"
            " with a safename inferred from the question's wording:\n"
            "  bank, bartlettuniversity, border, calypsocasino, chalet, closequarter,\n"
            "  clubhouse, coastline, consulate, district, emeraldplains, favela, fortress,\n"
            "  herefordbase, house, kafedostoyevsky, kanal, lair, nighthavenlabs, oregon,\n"
            "  outback, presidentialplane, skyscraper, stadiumalpha, stadiumbravo,\n"
            "  themepark, tower, villa, yacht\n"
            "Players name maps by their short form. Match the map the question names to the\n"
            "safename it abbreviates: Kafe -> kafedostoyevsky, Bartlett -> bartlettuniversity,\n"
            "Plane -> presidentialplane, Hereford -> herefordbase, Nighthaven -> nighthavenlabs,\n"
            "Emerald -> emeraldplains, Calypso -> calypsocasino, Close Quarters -> closequarter\n"
            "name is the display name (e.g. 'Chalet'); safename is lowercase/normalized for\n"
            "  matching (e.g. 'chalet'). Prefer name in SELECT output shown to the user;\n"
            "  use safename only for internal filtering/matching."
        ),
    },
    {
        "id": "table_ranks",
        "content": (
            "Table: ranks\n"
            "One row per rank DIVISION per rank-system version, with its MMR band.\n"
            "Columns: id, name, min_mmr, max_mmr, version, tier_id\n"
            "Name holds a DIVISION, not a bare tier: 'Gold 1'..'Gold 5', 'Platinum 3'. The\n"
            "  only undivided names are 'Unranked', 'Champion', and 'Diamond' before v5, so\n"
            "  filtering name = 'Gold' matches nothing -- join rank_tiers instead.\n"
            "Version is v1..v6, and the same tier has different divisions and MMR bands in\n"
            "  each (v6 added Emerald and moved Gold to 5 divisions), so a query spanning\n"
            "  versions double-counts. Filter to one version unless asked otherwise.\n"
            "Tier_id is the FK to rank_tiers."
        ),
    },
    {
        "id": "table_rank_tiers",
        "content": (
            "Table: rank_tiers\n"
            "The nine rank TIERS, version-independent: Unranked, Copper, Bronze, Silver, Gold,\n"
            "  Platinum, Emerald, Diamond, Champion.\n"
            "Columns: id, name, sort_order\n"
            "Sort_order ascends with skill (Unranked is NULL); use it, never alphabetical\n"
            "  order, to rank tiers.\n"
            "This is the bridge between round_performance.skillrank (which stores a bare tier\n"
            "  name like 'Gold') and ranks (which stores divisions like 'Gold 3').\n"
            "Join round_performance to it on rank_tiers.name = round_performance.skillrank."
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
        # Split from a single combined chunk (issue #151): one chunk covering both grains grew
        # large enough to win a top_k slot on unrelated questions and evict
        # table_round_performance. Keep these two small and topically tight, and keep the
        # cross-references at the end of each so neither half misleads when retrieved alone.
        "id": "win_rate_calculation",
        "content": (
            "How to calculate win rate at player-row grain:\n"
            "haswon is a BOOLEAN column in round_performance, and is always equal to\n"
            "(role = winrole).\n"
            "Win rate as a decimal:    SUM(CASE WHEN haswon THEN 1 ELSE 0 END)::float / COUNT(*)\n"
            "Win rate as a percentage: ROUND(100.0 * SUM(CASE WHEN haswon THEN 1 ELSE 0 END)\n"
            "                                / COUNT(*), 2)\n"
            "Each row is one player in one round, so COUNT(*) counts player-rounds, not unique\n"
            "rounds. Use this grain whenever the win rate is ABOUT, or is RESTRICTED TO, a\n"
            "PLAYER-SCOPED column — one that varies from player to player inside a single round:\n"
            "role, team, operator_id, the primary/secondary weapon columns, nbkills, isdead,\n"
            "clearancelevel, skillrank. Filter with WHERE, GROUP BY the attribute, and keep plain\n"
            "COUNT(*) as the denominator.\n"
            "SELECTING ONE SIDE'S PLAYER-ROWS — for counting rows, breaking rows down by another\n"
            "column, or any metric already at player-row grain. Filter on role: role is the side\n"
            "that row's own player played. Do NOT use winrole to select a side. winrole names the\n"
            "round's winner and is identical on every row of that round, so filtering on it keeps\n"
            "BOTH sides' players and roughly doubles the rows. Combine role with haswon to pick\n"
            "that side's wins or losses: role = 'Attacker' AND haswon = false gives the rows where\n"
            "attackers lost, whereas winrole = 'Defender' gives every player-row of every\n"
            "defender-won round, attackers and defenders alike.\n"
            "This paragraph is about choosing player-rows; it does NOT override the grain rules\n"
            "below. In particular a SIDE's win rate under round-scoped filters is not computed by\n"
            "selecting one side's rows at all — it deduplicates to one row per round and reads\n"
            "winrole as that round's winner, so do not rewrite it as WHERE role = '<side>' over\n"
            "player-rows.\n"
            "A question naming particular operators is an operator-level win rate at this grain\n"
            "even when it also uses a side word like \"attacker\" or \"defender\" — the side word is\n"
            "saying which operators are meant, not naming the unit of analysis.\n"
            "Always match operators and maps on their safename columns — operators.safename and\n"
            "maps.safename — never on the display columns operators.name or maps.name, which may\n"
            "contain spaces or non-ASCII characters that a hand-written literal fails to match.\n"
            "safename is the display name lowercased with spaces and punctuation removed. It is\n"
            "NOT the raw dump form held in mapname_raw / operator_raw, which is uppercase and\n"
            "underscore- or hyphen-separated: do not convert a name into that raw style when\n"
            "comparing against safename.\n"
            "A player-scoped FILTER also forces this grain, even when the result is split by side.\n"
            "skillrank and clearancelevel describe a player, not a round: a round has no single\n"
            "skill rank, and a filtered round usually contains such players on only one of the two\n"
            "sides. So \"attacker vs defender win rate at a given rank\" means \"when a player of\n"
            "that rank attacked, how often did their team win\" — put the player-scoped filter in\n"
            "the outer WHERE and GROUP BY rp.role, at player-row grain.\n"
            "Because a player-scoped filter selects a SUBPOPULATION rather than splitting each\n"
            "round into two halves, the two sides' win rates are then NOT expected to sum to 100%.\n"
            "A sum above 100 means players matching that filter outperform the overall average on\n"
            "both sides. That is a real finding, not an error — never redefine the query to force\n"
            "the total to 100.\n"
            "EXCEPTION: a SIDE's win rate whose filters are ALL round-scoped (map, gamemode,\n"
            "platform, date, objective) does not belong at this grain — it deduplicates to one row\n"
            "per round first. See the separate guidance on the win rate of a side."
        ),
    },
    {
        "id": "win_rate_by_side_calculation",
        "content": (
            "Win rate of a SIDE — attacker vs defender win rate, attack-side or defense-side win\n"
            "rate, highest attacker win rate by map, defender win rate in a game mode:\n"
            "DEDUPLICATE TO ONE ROW PER ROUND FIRST — and use this grain only when EVERY filter is\n"
            "ROUND-scoped, i.e. constant across all of a round's rows: map, gamemode, platform,\n"
            "dateid, objectivelocation, endroundreason.\n"
            "round_performance holds one row per player per round, and rows per round are uneven\n"
            "(1-5 per side, varying independently between the sides and correlated with which side\n"
            "won), so a player-row COUNT(*) denominator weights each round by recorded headcount\n"
            "and inflates BOTH sides — attacker plus defender comes out near 102%, not 100%.\n"
            "winrole is which side WON the round (constant across the round's rows); role is which\n"
            "side this row's player played. At round grain winrole is the correct column. Dedup on\n"
            "(matchid, roundnumber, winrole), keeping filters inside the CTE and any GROUP BY key\n"
            "in its SELECT DISTINCT list, then take each side's share of the rounds:\n"
            "    WITH rounds AS (\n"
            "        SELECT DISTINCT m.name AS map, rp.matchid, rp.roundnumber, rp.winrole\n"
            "        FROM round_performance rp JOIN maps m ON rp.map_id = m.id\n"
            "        WHERE rp.gamemode = 'BOMB'\n"
            "    )\n"
            "    SELECT map,\n"
            "           ROUND(100.0 * SUM(CASE WHEN winrole = 'Attacker' THEN 1 ELSE 0 END)\n"
            "                 / COUNT(*), 2) AS attacker_win_rate_pct\n"
            "    FROM rounds GROUP BY map ORDER BY attacker_win_rate_pct DESC\n"
            "For one row per side in a single scope, drop the grouping key, GROUP BY winrole, and\n"
            "divide by (SELECT COUNT(*) FROM rounds).\n"
            "NEVER put a PLAYER-scoped filter (skillrank, clearancelevel, an operator, a weapon)\n"
            "inside the dedup CTE. Doing so silently redefines the metric as \"rounds containing at\n"
            "least one matching player on EITHER side\", a different population that only looks\n"
            "correct because it is forced to total 100%. A win rate restricted by a player-scoped\n"
            "column belongs at player-row grain — see the player-row win rate guidance.\n"
            "Never mix the two grains either: a winrole numerator over a player-row COUNT(*)\n"
            "denominator double-counts and exceeds 100%.\n"
            "Only a side's win rate under round-scoped filters is expected to total 100% across the\n"
            "two sides. Plain row counts and breakdowns by reason are not win rates at all — do not\n"
            "apply this dedup to them."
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
