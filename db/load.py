"""
Load encyclopedia CSVs and the Season 5 ranked dump into Postgres.

Usage:
    python db/load.py                    # encyclopedia + 1 ranked file (~940 MB)
    python db/load.py --ranked-files 3   # encyclopedia + up to 3 not-yet-loaded ranked files
    python db/load.py --all              # all 22 ranked files (~20 GB, takes a while)
    python db/load.py --enc-only         # encyclopedia tables only, skip ranked data
    python db/load.py --skip-enc         # skip encyclopedia, ranked data only

Prerequisites:
    createdb siege_coach
    psql siege_coach < db/schema.sql
    pip install -r requirements.txt
    Copy .env.example to .env and fill in DATABASE_URL
"""

import ast
import csv
import os
from datetime import datetime
import sys
import argparse
from pathlib import Path

import psycopg2
import psycopg2.extras
from dotenv import load_dotenv

from siege_coach_backend.data.connection import get_conn

load_dotenv()

ROOT = Path(__file__).parent.parent
ENC_DIR = ROOT / "r6 encyclopedia"
RANKED_DIR = ROOT / "r6 ranked data - historical"

BATCH_SIZE = 10_000


def _safe_int(v):
    """Coerce a CSV/JSON value to int, or None when it is genuinely absent.

    Tests emptiness explicitly rather than by truthiness: a legitimate 0 is falsy, and the
    old `if not v` guard silently stored it as NULL (issue #21). That was not hypothetical --
    r6data returns min_mmr=0 for Unranked, so ranks held ('Unranked', NULL, 999, 'v6').
    """
    if v is None or v in ("null", "None", ""):
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _parse_season_start_date(start):
    """seasons.csv start_date is YYYY-MM-DD except two known upstream-corrupt rows
    (Y8S2, Y8S3) which are YYYY-DD-MM. Try the correct format first so real dates with
    day <= 12 aren't misread as swapped (issue #110); only fall back to the swapped
    format when YYYY-MM-DD is impossible, mirroring load_encyclopedia_from_api.py's
    validation. Returns the input unchanged if neither format parses."""
    try:
        datetime.strptime(start, "%Y-%m-%d")
        return start
    except ValueError:
        pass
    try:
        return datetime.strptime(start, "%Y-%d-%m").strftime("%Y-%m-%d")
    except ValueError:
        return start


def _safe_bool(v):
    if v == "1":
        return True
    if v == "0":
        return False
    return None


def parse_py_list(s):
    """Parse a Python list-literal string like \"['Intel', 'Front line']\"."""
    if not s or s.strip() in ("None", "[]", ""):
        return []
    try:
        return ast.literal_eval(s)
    except (ValueError, SyntaxError):
        return [s]


def normalize_name(s):
    """Lowercase + strip spaces and underscores — used to match map/operator names across datasets."""
    return s.lower().replace(" ", "").replace("_", "") if s else ""


# ---------------------------------------------------------------------------
# Encyclopedia loaders
# ---------------------------------------------------------------------------

def load_operators(cur):
    path = ENC_DIR / "operators.csv"
    rows = []
    with open(path, encoding="utf-8") as f:
        for row in csv.DictReader(f):
            roles = parse_py_list(row.get("roles", ""))
            rows.append((
                row["name"].strip(),
                row["safename"].strip(),
                row.get("realname") or None,
                row.get("birthplace") or None,
                _safe_int(row.get("age")),
                row.get("date_of_birth") or None,
                row.get("season_introduced") or None,
                _safe_int(row.get("health")),
                _safe_int(row.get("speed")),
                row.get("unit") or None,
                row.get("country_code") or None,
                roles,
                row.get("side") or None,
            ))
    psycopg2.extras.execute_values(
        cur,
        """
        INSERT INTO operators
            (name, safename, realname, birthplace, age, date_of_birth,
             season_introduced, health, speed, unit, country_code, roles, side)
        VALUES %s
        ON CONFLICT (safename) DO NOTHING
        """,
        rows,
        template="(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
    )
    print(f"  operators: {len(rows)} rows")


def load_weapons_and_junction(cur):
    weapon_rows = []
    op_weapon_pairs = []  # (operator_display_name, weapon_name)

    path = ENC_DIR / "weapons.csv"
    with open(path, encoding="utf-8") as f:
        for row in csv.DictReader(f):
            weapon_rows.append((
                row["name"].strip(),
                row.get("type") or None,
                _safe_int(row.get("stats_damage")),
                _safe_int(row.get("stats_firerate")),
                _safe_int(row.get("stats_ammo")),
                _safe_int(row.get("stats_maxammo")),
                _safe_int(row.get("stats_difficulty")),
                row.get("scopes") or None,
                row.get("barrels") or None,
                row.get("grips") or None,
            ))
            for op_name in (row.get("operators") or "").split(";"):
                op_name = op_name.strip()
                if op_name:
                    op_weapon_pairs.append((op_name, row["name"].strip()))

    psycopg2.extras.execute_values(
        cur,
        """
        INSERT INTO weapons
            (name, type, damage, fire_rate, ammo, max_ammo, difficulty, scopes, barrels, grips)
        VALUES %s
        ON CONFLICT (name) DO NOTHING
        """,
        weapon_rows,
    )
    print(f"  weapons: {len(weapon_rows)} rows")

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

    if junction_rows:
        psycopg2.extras.execute_values(
            cur,
            "INSERT INTO operator_weapons (operator_id, weapon_id) VALUES %s ON CONFLICT DO NOTHING",
            junction_rows,
        )
    print(f"  operator_weapons: {len(junction_rows)} rows")


def load_maps(cur):
    path = ENC_DIR / "maps.csv"
    rows = []
    with open(path, encoding="utf-8") as f:
        for row in csv.DictReader(f):
            name = row["name"].strip()
            rows.append((
                name,
                normalize_name(name),
                row.get("location") or None,
                row.get("releaseDate") or None,
                row.get("playlists") or None,
                row.get("mapReworked") or None,
            ))
    psycopg2.extras.execute_values(
        cur,
        """
        INSERT INTO maps (name, safename, location, release_date, playlists, map_reworked)
        VALUES %s ON CONFLICT (safename) DO NOTHING
        """,
        rows,
    )
    print(f"  maps: {len(rows)} rows")


def load_ranks(cur):
    path = ENC_DIR / "ranks.csv"
    rows = []
    with open(path, encoding="utf-8") as f:
        for row in csv.DictReader(f):
            rows.append((row["name"], _safe_int(row.get("min_mmr")),
                         _safe_int(row.get("max_mmr")), row.get("version") or None))
    psycopg2.extras.execute_values(
        cur,
        "INSERT INTO ranks (name, min_mmr, max_mmr, version) VALUES %s ON CONFLICT DO NOTHING",
        rows,
    )
    print(f"  ranks: {len(rows)} rows")


def load_seasons(cur):
    path = ENC_DIR / "seasons.csv"
    rows = []
    with open(path, encoding="utf-8") as f:
        for row in csv.DictReader(f):
            start = row.get("start_date") or None
            if start in ("null", "None", ""):
                start = None
            if start:
                start = _parse_season_start_date(start)
            rows.append((
                row["name"],
                row.get("map") or None,
                row.get("description") or None,
                row.get("code") or None,
                start,
            ))
    psycopg2.extras.execute_values(
        cur,
        """
        INSERT INTO seasons (name, map, description, code, start_date)
        VALUES %s ON CONFLICT (code) DO NOTHING
        """,
        rows,
    )
    print(f"  seasons: {len(rows)} rows")


# ---------------------------------------------------------------------------
# Ranked data loader
# ---------------------------------------------------------------------------

def build_lookup_dicts(cur):
    cur.execute("SELECT id, safename FROM operators")
    op_by_safe = {}
    for oid, safe in cur.fetchall():
        op_by_safe[safe] = oid
        op_by_safe[safe.replace(" ", "")] = oid  # "solid snake" and "solidsnake"

    cur.execute("SELECT id, safename FROM maps")
    map_by_safe = {safe: mid for mid, safe in cur.fetchall()}

    return op_by_safe, map_by_safe


def get_loaded_ranked_files(cur):
    """Filenames already recorded as ingested into round_performance (issue #111)."""
    cur.execute("SELECT filename FROM loaded_ranked_files")
    return {row[0] for row in cur.fetchall()}


def mark_ranked_file_loaded(cur, filename, row_count):
    cur.execute(
        "INSERT INTO loaded_ranked_files (filename, row_count) VALUES (%s, %s) "
        "ON CONFLICT (filename) DO NOTHING",
        (filename, row_count),
    )


def select_pending_ranked_files(ranked_files, loaded_filenames, n_requested, load_all):
    """Given all discovered ranked CSV paths and the set of filenames already recorded in
    loaded_ranked_files, returns the paths to load this run -- already-loaded files are
    skipped, so a re-run or a --ranked-files bump only ever adds new files (issue #111)."""
    pending = [p for p in ranked_files if p.name not in loaded_filenames]
    n = len(pending) if load_all else min(n_requested, len(pending))
    return pending[:n]


# The five '<UNIT>-RESERVE' values (GSG9/SAS/SWAT/GIGN/SPETSNAZ) are the pre-Y9S2 generic
# Recruit, who played either side -- so a single operator row can't carry a truthful side.
# They resolve to two side-split synthetic rows by the player-round's own role column
# (issue #112: 55,533 rows, 1.4%, were silently NULL and excluded from every operator join).
# Deliberately NOT mapped to the catalog's 'striker'/'sentry' (the Y9S2 Recruit replacements)
# or its bare 'recruit' row (side='defender', wrong for the 25,158 attacker rounds).
RECRUIT_SAFENAMES = {"Attacker": "recruitattacker", "Defender": "recruitdefender"}


def resolve_operator(raw, op_by_safe, role=None):
    """
    Ranked data uses 'SWAT-CASTLE' format (unit prefix + safename uppercase).
    Extract everything after the first '-', lowercase, strip underscores.
    '<UNIT>-RESERVE' is the legacy Recruit and resolves by the row's role instead.
    """
    if not raw:
        return None
    parts = raw.split("-", 1)
    candidate = parts[-1].lower().replace("_", " ")
    if candidate == "reserve":
        safename = RECRUIT_SAFENAMES.get((role or "").capitalize())
        return op_by_safe.get(safename) if safename else None
    return op_by_safe.get(candidate.replace(" ", "")) or op_by_safe.get(candidate)


# A few raw ranked-dump map codes never match any encyclopedia safename via normalize_name()
# alone: FAVELAS is singular "Favela" in the encyclopedia, PLANE is "Presidential Plane", and
# BARTLETT_U. is a retired map absent from both the old CSV and the live r6data API (see
# docs/superpowers/specs/2026-07-05-encyclopedia-api-migration-design.md). Without this,
# 752,714 of 4,000,000 round_performance rows (18.8%) silently get map_id = NULL and are
# excluded from every map-joined historical query.
MAP_ALIASES = {
    "FAVELAS": "favela",
    "PLANE": "presidentialplane",
    "BARTLETT_U.": "bartlettuniversity",
}


def resolve_map(raw, map_by_safe):
    """'CLUB_HOUSE' -> 'clubhouse' -> map FK, checking MAP_ALIASES first."""
    if not raw:
        return None
    if raw in MAP_ALIASES:
        return map_by_safe.get(MAP_ALIASES[raw])
    return map_by_safe.get(normalize_name(raw))


# Issue #170: round_performance is now a VIEW over the normalized round_performance_data, and a
# 19-join view is not auto-updatable -- inserts must target the physical table with SMALLINT ids.
# {csv column: lookup table}. skillrank uses rank_tiers, seeded from `ranks` (issue #169); the
# rest are seeded from the dump's own values, so an unseen value is added on the fly rather than
# failing the load with a foreign-key violation.
RP_LOOKUPS = {
    "platform": "rp_platforms",
    "gamemode": "rp_gamemodes",
    "winrole": "rp_sides",
    "role": "rp_sides",
    "endroundreason": "rp_end_round_reasons",
    "skillrank": "rank_tiers",
    "primaryweapon": "rp_weapons",
    "secondaryweapon": "rp_weapons",
    "primaryweapontype": "rp_weapon_types",
    "secondaryweapontype": "rp_weapon_types",
    "primarysight": "rp_sights",
    "secondarysight": "rp_sights",
    "primarygrip": "rp_grips",
    "secondarygrip": "rp_grips",
    "primaryunderbarrel": "rp_underbarrels",
    "secondaryunderbarrel": "rp_underbarrels",
    "primarybarrel": "rp_barrels",
    "secondarybarrel": "rp_barrels",
    "secondarygadget": "rp_gadgets",
}


def load_rp_lookups(cur):
    """{lookup table: {name: id}} for every round_performance lookup."""
    cache = {}
    for table in set(RP_LOOKUPS.values()):
        cur.execute(f"SELECT name, id FROM {table}")
        cache[table] = dict(cur.fetchall())
    return cache


def resolve_lookup(cur, cache, column, value):
    """Value -> lookup id, inserting the value if this dump is the first to contain it.

    A brand-new weapon or end-round reason in a later CSV must not fail the load, but it also
    must not be silently dropped to NULL -- db/CLAUDE.md records an 18.8%-silently-NULL incident
    from exactly that failure mode.
    """
    if value is None or value == "":
        return None
    table = RP_LOOKUPS[column]
    ids = cache[table]
    if value not in ids:
        cur.execute(
            f"INSERT INTO {table} (name) VALUES (%s) ON CONFLICT (name) DO UPDATE "
            f"SET name = EXCLUDED.name RETURNING id",
            (value,),
        )
        ids[value] = cur.fetchone()[0]
    return ids[value]


def load_ranked_file(cur, path, op_by_safe, map_by_safe):
    total = 0
    batch = []
    lookups = load_rp_lookups(cur)

    def flush():
        nonlocal total
        if not batch:
            return
        psycopg2.extras.execute_values(
            cur,
            """
            INSERT INTO round_performance_data (
                dateid, platform_id, gamemode_id, mapname_raw, map_id,
                matchid, roundnumber, objectivelocation, winrole_id, endroundreason_id,
                roundduration, clearancelevel, skillrank_id, role_id, team, haswon,
                operator_raw, operator_id, nbkills, isdead,
                primaryweapon_id, primaryweapontype_id, primarysight_id, primarygrip_id,
                primaryunderbarrel_id, primarybarrel_id,
                secondaryweapon_id, secondaryweapontype_id, secondarysight_id, secondarygrip_id,
                secondaryunderbarrel_id, secondarybarrel_id, secondarygadget_id
            ) VALUES %s
            """,
            batch,
            page_size=BATCH_SIZE,
        )
        total += len(batch)
        batch.clear()

    with open(path, encoding="utf-8") as f:
        for i, row in enumerate(csv.DictReader(f)):
            op_raw = row.get("operator", "")
            map_raw = row.get("mapname", "")

            def lk(column):
                return resolve_lookup(cur, lookups, column, row.get(column))

            batch.append((
                _safe_int(row.get("dateid")),
                lk("platform"),
                lk("gamemode"),
                map_raw,
                resolve_map(map_raw, map_by_safe),
                _safe_int(row.get("matchid")),
                _safe_int(row.get("roundnumber")),
                row.get("objectivelocation"),
                lk("winrole"),
                lk("endroundreason"),
                _safe_int(row.get("roundduration")),
                _safe_int(row.get("clearancelevel")),
                lk("skillrank"),
                lk("role"),
                _safe_int(row.get("team")),
                _safe_bool(row.get("haswon")),
                op_raw,
                resolve_operator(op_raw, op_by_safe, row.get("role")),
                _safe_int(row.get("nbkills")),
                _safe_bool(row.get("isdead")),
                lk("primaryweapon"),
                lk("primaryweapontype"),
                lk("primarysight"),
                lk("primarygrip"),
                lk("primaryunderbarrel"),
                lk("primarybarrel"),
                lk("secondaryweapon"),
                lk("secondaryweapontype"),
                lk("secondarysight"),
                lk("secondarygrip"),
                lk("secondaryunderbarrel"),
                lk("secondarybarrel"),
                lk("secondarygadget"),
            ))

            if len(batch) >= BATCH_SIZE:
                flush()
                if (total % 500_000) == 0:
                    print(f"    {total:,} rows...", flush=True)

    flush()
    return total


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="Load R6 data into Postgres")
    parser.add_argument("--ranked-files", type=int, default=1, metavar="N",
                        help="Number of not-yet-loaded ranked CSV files to load (default: 1)")
    parser.add_argument("--all", action="store_true",
                        help="Load all ranked files (~20 GB total)")
    parser.add_argument("--enc-only", action="store_true",
                        help="Load encyclopedia tables only")
    parser.add_argument("--skip-enc", action="store_true",
                        help="Skip encyclopedia tables, load ranked data only")
    args = parser.parse_args()

    conn = get_conn()
    conn.autocommit = False
    cur = conn.cursor()

    try:
        if not args.skip_enc:
            print("Loading encyclopedia tables...")
            load_operators(cur)
            load_weapons_and_junction(cur)
            load_maps(cur)
            load_ranks(cur)
            load_seasons(cur)
            conn.commit()
            print("Encyclopedia done.\n")

        if not args.enc_only:
            ranked_files = sorted(RANKED_DIR.glob("datadump_s5-*.csv"))
            if not ranked_files:
                print(f"No ranked CSV files found in {RANKED_DIR}")
                sys.exit(1)

            loaded = get_loaded_ranked_files(cur)
            already_loaded_count = sum(1 for p in ranked_files if p.name in loaded)
            to_load = select_pending_ranked_files(ranked_files, loaded, args.ranked_files, args.all)

            if already_loaded_count:
                print(f"Skipping {already_loaded_count} already-loaded file(s).")
            if not to_load:
                print("Nothing new to load.")
            else:
                print(f"Loading {len(to_load)} new ranked file(s)...")
                op_by_safe, map_by_safe = build_lookup_dicts(cur)
                total = 0
                for i, path in enumerate(to_load, 1):
                    print(f"  [{i}/{len(to_load)}] {path.name}...", flush=True)
                    count = load_ranked_file(cur, path, op_by_safe, map_by_safe)
                    mark_ranked_file_loaded(cur, path.name, count)
                    conn.commit()
                    print(f"    done: {count:,} rows")
                    total += count

                print(f"\nRanked data total: {total:,} rows")

    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()


if __name__ == "__main__":
    main()
