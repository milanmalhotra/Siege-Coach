"""
Loads the five encyclopedia tables (operators, weapons, maps, ranks, seasons) plus the
operator_weapons junction table from r6data's live catalog endpoints, replacing the static
Kaggle CSV snapshot in db/load.py -- that CSV is stale (confirmed live: 28 maps vs. its 27,
43 seasons vs. its 42). db/load.py's ranked-dump loading is untouched; see GitHub issue #19
for the separate, unresolved question of population-level historical data.

Run manually whenever you want to refresh (e.g. after a game balance patch):
    venv/Scripts/python db/load_encyclopedia_from_api.py
"""

import os
from datetime import datetime

import psycopg2.extras
import requests
from dotenv import load_dotenv

from load import _safe_int, get_conn, normalize_name

load_dotenv()

CATALOG_BASE_URL = "https://api.r6data.com/api"


class R6DataCatalogError(Exception):
    def __init__(self, status_code, body):
        self.status_code = status_code
        self.body = body
        super().__init__(f"r6data catalog API error (status {status_code}): {body[:300]}")


def _get_api_key():
    key = os.getenv("R6DATA_API_KEY")
    if not key:
        raise RuntimeError("R6DATA_API_KEY not set in environment")
    return key


def _r6_get(path, params=None):
    """
    GET one r6data catalog endpoint (e.g. 'operators', 'maps') and return the parsed JSON list.
    Never passes name/type filters -- r6data's own filters do substring matching (confirmed:
    name=Ash also returns Clash), so callers always fetch the full list and filter client-side.
    """
    headers = {"api-key": _get_api_key()}
    try:
        r = requests.get(f"{CATALOG_BASE_URL}/{path}", headers=headers, params=params or {}, timeout=15)
    except requests.RequestException as e:
        raise R6DataCatalogError(0, str(e))

    if r.status_code >= 400:
        raise R6DataCatalogError(r.status_code, r.text)

    return r.json()


def _map_operator_row(api_row):
    return (
        api_row["name"].strip(),
        api_row["safename"].strip(),
        api_row.get("realname") or None,
        api_row.get("birthplace") or None,
        _safe_int(api_row.get("age")),
        api_row.get("date_of_birth") or None,
        api_row.get("season_introduced") or None,
        _safe_int(api_row.get("health")),
        _safe_int(api_row.get("speed")),
        api_row.get("unit") or None,
        api_row.get("country_code") or None,
        api_row.get("roles") or [],
        api_row.get("side") or None,
    )


# The ranked dump's five '<UNIT>-RESERVE' values are the pre-Y9S2 generic Recruit, retired
# when Y9S2 (New Blood) replaced them with Striker (attack) and Sentry (defense) -- so, like
# Bartlett University above, no live catalog source will ever return them. The legacy Recruit
# played EITHER side, which no single operator row can represent truthfully (the catalog's own
# bare 'recruit' row says side='defender'); these two side-split rows let each player-round
# resolve by its own role column (issue #112: 55,533 rows were silently excluded from every
# operator-joined query). Attribute columns are NULL because the legacy Recruit had selectable
# loadouts and no fixed health/speed/unit. Distinct rows from 'striker'/'sentry' by design.
RECRUIT_ROWS = [
    ("Recruit (Attacker)", "recruitattacker", None, None, None, None,
     "Y0S0", None, None, None, None, [], "attacker"),
    ("Recruit (Defender)", "recruitdefender", None, None, None, None,
     "Y0S0", None, None, None, None, [], "defender"),
]


# Operators announced on ubisoft.com that r6data's catalog has not published yet. Unlike
# RECRUIT_ROWS above, these are temporary: the catalog does pick each one up, at which point its
# values supersede these and the row here can be deleted. Until then a fresh load would have no
# Noor at all, and the ubisoft.com scrapers (load_operator_abilities.py, load_operator_gadgets.py)
# would skip him too, since both match on an existing operators.safename.
#
# Sourced from https://www.ubisoft.com/en-us/game/rainbow-six/siege/game-info/operators/noor.
# health/speed are the filled stars on that page (2 of 3 each). `unit` is the one field the page
# omits -- it publishes a Squad for every other operator but not for Noor -- so it holds the
# Egyptian special forces unit his biography names rather than a Rainbow squad.
PENDING_OPERATOR_ROWS = [
    ("Noor", "noor", "Ahmed Murad", "Beni Suef, Egypt", 28, "April 3rd",
     "Y11S3", 2, 2, "Unit 777", "EG", ["ANTI-ENTRY", "CROWD CONTROL"], "defender"),
]


# Guns ubisoft.com publishes that r6data's weapon catalog has never carried, on the same
# temporary footing as PENDING_OPERATOR_ROWS. Column order matches the weapons insert.
#
# Stats come from the Rainbow Six Fandom wiki (damage per hit, rate of fire, magazine, and for
# the PMR90A2 the "21+120" total). r6data's `difficulty` and its enumerated
# scopes/barrels/grips strings have no wiki equivalent and are left NULL rather than invented.
PENDING_WEAPON_ROWS = [
    ("PMR90A2", "Marksman Rifle", 62, 450, 20, 141, None, None, None, None),
    ("XK23", "Assault Rifle", 49, 675, 35, None, None, None, None, None),
    ("TACIT .45", "Handgun", 52, 450, 8, None, None, None, None, None),
]

# r6data misspells Caveira's Luison. The game's own replay data records LUISON and ubisoft.com
# writes Luison; the string "Lusion" appears in neither. Corrected on the way in -- both for the
# weapons row and for the junction, which resolves pairs by the catalog's own weapon name.
WEAPON_NAME_CORRECTIONS = {"Lusion": "Luison"}

# (operator safename, weapons.name) pairs the catalog does not produce. The junction is built
# from each WEAPON's `operators` field, so a gun r6data has never heard of contributes nothing,
# and a stale `operators` field silently drops a real pairing. Every pair below is confirmed
# against the operator's own ubisoft.com loadout.
#
# Solid Snake accounts for three of these on his own: r6data lists him on no weapon at all.
PENDING_OPERATOR_WEAPONS = [
    ("noor", "Commando 9"),
    ("noor", "Alda 5.56"),
    ("noor", "1911 Tacops"),
    ("noor", "Bailiff 410"),
    ("solid snake", "F2"),
    ("solid snake", "PMR90A2"),
    ("solid snake", "TACIT .45"),
    ("capitao", "PMR90A2"),
    ("hibana", "PMR90A2"),
    ("nokk", "PMR90A2"),
    ("thatcher", "PMR90A2"),
    ("dokkaebi", "XK23"),
    ("flores", "T-95 LSW"),
    ("maverick", "C75 Auto"),
    ("maverick", "Reaper MK2"),
    ("mozzie", "Super Shorty"),
    ("thermite", "ITA12S"),
]


def _pending_rows_still_missing(api_rows, override_rows, api_field, row_index):
    """Drop any override the catalog has caught up on. Overrides and catalog rows go into one
    INSERT ... ON CONFLICT DO UPDATE, and Postgres rejects a statement whose values conflict on
    the same key twice, so without this the load would start failing the day r6data publishes
    the operator or season -- exactly when the override stops being needed."""
    seen = {str(r.get(api_field) or "").strip().lower() for r in api_rows}
    return [r for r in override_rows if str(r[row_index]).strip().lower() not in seen]


def load_operators(cur):
    api_rows = _r6_get("operators")
    rows = [_map_operator_row(r) for r in api_rows]
    rows.extend(RECRUIT_ROWS)
    rows.extend(_pending_rows_still_missing(api_rows, PENDING_OPERATOR_ROWS, "safename", 1))
    psycopg2.extras.execute_values(
        cur,
        """
        INSERT INTO operators
            (name, safename, realname, birthplace, age, date_of_birth,
             season_introduced, health, speed, unit, country_code, roles, side)
        VALUES %s
        ON CONFLICT (safename) DO UPDATE SET
            name = EXCLUDED.name,
            realname = EXCLUDED.realname,
            birthplace = EXCLUDED.birthplace,
            age = EXCLUDED.age,
            date_of_birth = EXCLUDED.date_of_birth,
            season_introduced = EXCLUDED.season_introduced,
            health = EXCLUDED.health,
            speed = EXCLUDED.speed,
            unit = EXCLUDED.unit,
            country_code = EXCLUDED.country_code,
            roles = EXCLUDED.roles,
            side = EXCLUDED.side
        """,
        rows,
        template="(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
    )
    print(f"  operators: {len(rows)} rows")


def _corrected_weapon_name(name):
    return WEAPON_NAME_CORRECTIONS.get(name.strip(), name.strip())


def _map_weapon_row(api_row):
    return (
        _corrected_weapon_name(api_row["name"]),
        api_row.get("type") or None,
        _safe_int(api_row.get("stats_damage")),
        _safe_int(api_row.get("stats_firerate")),
        _safe_int(api_row.get("stats_ammo")),
        _safe_int(api_row.get("stats_maxammo")),
        _safe_int(api_row.get("stats_difficulty")),
        api_row.get("scopes") or None,
        api_row.get("barrels") or None,
        api_row.get("grips") or None,
    )


def load_weapons_and_junction(cur):
    api_rows = _r6_get("weapons")
    weapon_rows = [_map_weapon_row(r) for r in api_rows]
    weapon_rows.extend(_pending_rows_still_missing(api_rows, PENDING_WEAPON_ROWS, "name", 0))

    # Rename in place ahead of the upsert. Going straight to the corrected name would insert it
    # as a second row and strand the misspelled one, since ON CONFLICT keys on name; renaming
    # keeps the existing id and everything referencing it.
    for wrong, right in WEAPON_NAME_CORRECTIONS.items():
        cur.execute("UPDATE weapons SET name = %s WHERE name = %s", (right, wrong))
        if cur.rowcount:
            print(f"  corrected weapon name {wrong!r} -> {right!r}")

    psycopg2.extras.execute_values(
        cur,
        """
        INSERT INTO weapons
            (name, type, damage, fire_rate, ammo, max_ammo, difficulty, scopes, barrels, grips)
        VALUES %s
        ON CONFLICT (name) DO UPDATE SET
            type = EXCLUDED.type,
            damage = EXCLUDED.damage,
            fire_rate = EXCLUDED.fire_rate,
            ammo = EXCLUDED.ammo,
            max_ammo = EXCLUDED.max_ammo,
            difficulty = EXCLUDED.difficulty,
            scopes = EXCLUDED.scopes,
            barrels = EXCLUDED.barrels,
            grips = EXCLUDED.grips
        """,
        weapon_rows,
    )
    print(f"  weapons: {len(weapon_rows)} rows")

    op_weapon_pairs = []
    for r in api_rows:
        weapon_name = _corrected_weapon_name(r["name"])
        for op_name in (r.get("operators") or "").split(";"):
            op_name = op_name.strip()
            if op_name:
                op_weapon_pairs.append((op_name, weapon_name))
    op_weapon_pairs.extend(PENDING_OPERATOR_WEAPONS)

    cur.execute("SELECT id, name FROM weapons")
    weapon_id = {name: wid for wid, name in cur.fetchall()}

    cur.execute("SELECT id, name, safename FROM operators")
    op_by_name = {}
    op_by_safe = {}
    for oid, name, safe in cur.fetchall():
        op_by_name[name.lower()] = oid
        op_by_safe[safe.lower()] = oid

    junction_rows = []
    unresolved_overrides = []
    for op_name, weapon_name in op_weapon_pairs:
        wid = weapon_id.get(weapon_name)
        oid = op_by_name.get(op_name.lower()) or op_by_safe.get(op_name.lower())
        if wid and oid:
            junction_rows.append((oid, wid))
        elif (op_name, weapon_name) in PENDING_OPERATOR_WEAPONS:
            # Catalog pairs name operators and guns the catalog itself defines, so one failing to
            # resolve is upstream noise. An override naming something that doesn't exist is a typo
            # here, and silently dropping it recreates the missing-link bug it was added to fix.
            unresolved_overrides.append((op_name, weapon_name))
    if unresolved_overrides:
        print(f"  WARNING: PENDING_OPERATOR_WEAPONS pairs that resolved to nothing: {unresolved_overrides}")

    # Full resync, not additive: a stale pairing (an operator losing a weapon in a balance
    # patch) would otherwise never be removed by an upsert, since junction rows have no
    # non-key columns to update -- a pairing either exists or it doesn't. Safe because every
    # refresh fetches the complete current weapon catalog, so this always rebuilds from a
    # full picture, and it runs inside the same transaction as everything else in main().
    cur.execute("DELETE FROM operator_weapons")
    if junction_rows:
        psycopg2.extras.execute_values(
            cur,
            "INSERT INTO operator_weapons (operator_id, weapon_id) VALUES %s ON CONFLICT DO NOTHING",
            junction_rows,
        )
    print(f"  operator_weapons: {len(junction_rows)} rows")


def _map_map_row(api_row):
    name = api_row["name"].strip()
    return (
        name,
        normalize_name(name),
        api_row.get("location") or None,
        api_row.get("releaseDate") or None,
        api_row.get("playlists") or None,
        api_row.get("mapReworked") or None,
    )


# Bartlett University is retired -- absent from both the old Kaggle CSV and the live r6data
# API, since no live source will ever return a map that isn't in the current game. It's real
# 2017 ranked-dump data (252,247 rows in datadump_s5-000.csv tagged BARTLETT_U.) that would
# otherwise be permanently excluded from every map-joined historical query. Values from public
# R6 Siege wiki/Liquipedia knowledge, format matched to other launch maps already in the table
# (see House/Bank/Clubhouse's release_date "Base game (December 2015)" convention).
BARTLETT_UNIVERSITY_ROW = (
    "Bartlett University",
    "bartlettuniversity",
    "Cambridge, Massachusetts",
    "Base game (December 2015)",
    "Quick Match, Standard, Ranked",
    "December 2016",
)


def load_maps(cur):
    api_rows = _r6_get("maps")
    rows = [_map_map_row(r) for r in api_rows]
    rows.append(BARTLETT_UNIVERSITY_ROW)
    psycopg2.extras.execute_values(
        cur,
        """
        INSERT INTO maps (name, safename, location, release_date, playlists, map_reworked)
        VALUES %s
        ON CONFLICT (safename) DO UPDATE SET
            name = EXCLUDED.name,
            location = EXCLUDED.location,
            release_date = EXCLUDED.release_date,
            playlists = EXCLUDED.playlists,
            map_reworked = EXCLUDED.map_reworked
        """,
        rows,
    )
    print(f"  maps: {len(rows)} rows")


RANK_VERSIONS = ["v1", "v2", "v3", "v4", "v5", "v6"]


def _map_rank_row(api_row, version):
    return (
        api_row["name"],
        _safe_int(api_row.get("min_mmr")),
        _safe_int(api_row.get("max_mmr")),
        version,
    )


def load_ranks(cur):
    rows = []
    for version in RANK_VERSIONS:
        api_rows = _r6_get("ranks", {"version": version})
        rows.extend(_map_rank_row(r, version) for r in api_rows)

    psycopg2.extras.execute_values(
        cur,
        """
        INSERT INTO ranks (name, min_mmr, max_mmr, version)
        VALUES %s
        ON CONFLICT (name, version) DO UPDATE SET
            min_mmr = EXCLUDED.min_mmr,
            max_mmr = EXCLUDED.max_mmr
        """,
        rows,
    )
    print(f"  ranks: {len(rows)} rows")
    load_rank_tiers(cur)


# Issue #169: the tier ("Gold") that a rank division ("Gold 3") belongs to. Derived from the
# already-loaded `ranks` rows rather than hardcoded, so a future rank-system version that adds a
# tier (as v6 added Emerald) picks it up for free. Needs no API call, which is why it is also
# callable standalone from scripts/backfill_rank_tiers.py.
RANK_DIVISION_SUFFIX = r' \d+$'


def load_rank_tiers(cur):
    cur.execute(
        f"""
        INSERT INTO rank_tiers (name, sort_order)
        SELECT regexp_replace(name, '{RANK_DIVISION_SUFFIX}', '') AS tier, MIN(min_mmr)
        FROM ranks
        GROUP BY tier
        ON CONFLICT (name) DO UPDATE SET sort_order = EXCLUDED.sort_order
        """
    )
    cur.execute(
        f"""
        UPDATE ranks r SET tier_id = rt.id
        FROM rank_tiers rt
        WHERE rt.name = regexp_replace(r.name, '{RANK_DIVISION_SUFFIX}', '')
          AND r.tier_id IS DISTINCT FROM rt.id
        """
    )
    cur.execute("SELECT count(*) FROM rank_tiers")
    print(f"  rank_tiers: {cur.fetchone()[0]} rows")


def _map_season_row(api_row):
    start = api_row.get("start_date") or None
    if start in ("null", "None", ""):
        start = None
    elif start is not None:
        # r6data's start_date is already ISO (YYYY-MM-DD) and is passed through unchanged when
        # valid -- no reformatting of an already-correct date. But live data has shown at least
        # one malformed value (Y8S2's "2023-30-05", month 30 doesn't exist -- likely an upstream
        # day/month transposition bug in r6data itself). Rather than let a bad date crash the
        # whole main() transaction with psycopg2.errors.DatetimeFieldOverflow, null it out and
        # warn, matching this codebase's convention of live-data paths never raising.
        try:
            datetime.strptime(start, "%Y-%m-%d")
        except ValueError:
            print(f"  WARNING: season {api_row.get('code')!r} has invalid start_date {start!r}, storing as NULL")
            start = None
    return (
        api_row["name"],
        api_row.get("map") or None,
        api_row.get("description") or None,
        api_row.get("code") or None,
        start,
    )


# The season PENDING_OPERATOR_ROWS' operators debut in, on the same temporary footing: without
# it, Noor's season_introduced names a season the DB has no row for. Column order matches the
# seasons insert below. Sourced from ubisoft.com's seasons page.
PENDING_SEASON_ROWS = [
    ("Split Fire",
     "Targeted map updates for Villa",
     "Operation Split Fire delivers major content updates, including a brand-new shield-counter "
     "Operator: Noor. He brings his Horus Lance gadget, a projectile that attaches to ballistic "
     "shields or surfaces before emitting flames! This season also introduces the new Legend "
     "Division for Ranked, a new 3v3 arcade mode, targeted map updates for Villa, and major "
     "balancing changes.",
     "Y11S3",
     "2026-09-01"),
]


def load_seasons(cur):
    api_rows = _r6_get("seasons")
    # seasons.code is TEXT UNIQUE, and Postgres treats NULL != NULL -- so a code-less season
    # would never trip the ON CONFLICT (code) below and would insert a fresh duplicate row on
    # every re-run, silently inflating season counts (issue #20). A season without a code can't
    # be meaningfully upserted anyway, so drop it before the insert and say so.
    rows = []
    for api_row in api_rows:
        if not api_row.get("code"):
            print(f"  WARNING: skipping season {api_row.get('name')!r} -- no code, cannot upsert")
            continue
        rows.append(_map_season_row(api_row))
    rows.extend(_pending_rows_still_missing(api_rows, PENDING_SEASON_ROWS, "code", 3))
    psycopg2.extras.execute_values(
        cur,
        """
        INSERT INTO seasons (name, map, description, code, start_date)
        VALUES %s
        ON CONFLICT (code) DO UPDATE SET
            name = EXCLUDED.name,
            map = EXCLUDED.map,
            description = EXCLUDED.description,
            start_date = EXCLUDED.start_date
        """,
        rows,
    )
    print(f"  seasons: {len(rows)} rows")


def main():
    conn = get_conn()
    conn.autocommit = False
    cur = conn.cursor()
    try:
        print("Refreshing encyclopedia tables from r6data API...")
        load_operators(cur)
        load_weapons_and_junction(cur)
        load_maps(cur)
        load_ranks(cur)
        load_seasons(cur)
        conn.commit()
        print("Done.")
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()


if __name__ == "__main__":
    main()
