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


def load_operators(cur):
    api_rows = _r6_get("operators")
    rows = [_map_operator_row(r) for r in api_rows]
    rows.extend(RECRUIT_ROWS)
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


def _map_weapon_row(api_row):
    return (
        api_row["name"].strip(),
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
        weapon_name = r["name"].strip()
        for op_name in (r.get("operators") or "").split(";"):
            op_name = op_name.strip()
            if op_name:
                op_weapon_pairs.append((op_name, weapon_name))

    cur.execute("SELECT id, name FROM weapons")
    weapon_id = {name: wid for wid, name in cur.fetchall()}

    cur.execute("SELECT id, name, safename FROM operators")
    op_by_name = {}
    op_by_safe = {}
    for oid, name, safe in cur.fetchall():
        op_by_name[name.lower()] = oid
        op_by_safe[safe.lower()] = oid

    junction_rows = []
    for op_name, weapon_name in op_weapon_pairs:
        wid = weapon_id.get(weapon_name)
        oid = op_by_name.get(op_name.lower()) or op_by_safe.get(op_name.lower())
        if wid and oid:
            junction_rows.append((oid, wid))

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
