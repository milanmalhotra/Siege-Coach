"""
Issue #170: normalize round_performance's 19 enum-like TEXT columns into SMALLINT foreign keys.

Rebuild-and-swap, not UPDATE-in-place. A 4M-row UPDATE writes 4M new row versions, roughly
doubling the heap until vacuumed and then requiring VACUUM FULL to reclaim -- so the table is
rebuilt compact with CREATE TABLE AS SELECT and swapped in by rename. One pass, no bloat, and the
new indexes are built dense.

The public name `round_performance` becomes a VIEW that reproduces every original column name by
joining the lookups; the physical table is `round_performance_data`. This is deliberate: the
column names are documented to the LLM in schema_chunks.py and appear throughout eval/cases.json,
so LLM-generated SQL must keep working unchanged. Postgres eliminates a LEFT JOIN to a unique key
when the column isn't referenced, so unrelated queries pay nothing for the 12 joins.

Safely re-runnable: detects an already-migrated database and no-ops.

Usage: venv/Scripts/python scripts/normalize_round_performance.py [--dry-run]
"""

import os
import sys

import psycopg2
from dotenv import load_dotenv

load_dotenv()

DRY_RUN = "--dry-run" in sys.argv

# lookup table -> the round_performance columns that draw from it.
# Primary/secondary pairs share a lookup where they share a domain (barrels overlap 7 of 8,
# sights 5 of 7, sides are identical); weapons are disjoint in this dataset but are still one
# domain. skillrank already has rank_tiers from issue #169 and is handled separately below.
LOOKUPS = {
    "rp_weapons":           ["primaryweapon", "secondaryweapon"],
    "rp_weapon_types":      ["primaryweapontype", "secondaryweapontype"],
    "rp_sights":            ["primarysight", "secondarysight"],
    "rp_grips":             ["primarygrip", "secondarygrip"],
    "rp_underbarrels":      ["primaryunderbarrel", "secondaryunderbarrel"],
    "rp_barrels":           ["primarybarrel", "secondarybarrel"],
    "rp_sides":             ["winrole", "role"],
    "rp_gadgets":           ["secondarygadget"],
    "rp_gamemodes":         ["gamemode"],
    "rp_platforms":         ["platform"],
    "rp_end_round_reasons": ["endroundreason"],
}

# skillrank -> rank_tiers (issue #169). Kept out of LOOKUPS because the table already exists and
# is seeded from `ranks`, not from round_performance's own distinct values.
SKILLRANK = ("skillrank", "rank_tiers")

# Columns carried through the rebuild untouched, in their original order.
PASSTHROUGH = [
    "id", "dateid", "mapname_raw", "map_id", "matchid", "roundnumber", "objectivelocation",
    "roundduration", "clearancelevel", "team", "haswon", "operator_raw", "operator_id",
    "nbkills", "isdead",
]

# The view's column order, matching the original CREATE TABLE so `SELECT *` is unchanged.
VIEW_COLUMN_ORDER = [
    "id", "dateid", "platform", "gamemode", "mapname_raw", "map_id", "matchid", "roundnumber",
    "objectivelocation", "winrole", "endroundreason", "roundduration", "clearancelevel",
    "skillrank", "role", "team", "haswon", "operator_raw", "operator_id", "nbkills", "isdead",
    "primaryweapon", "primaryweapontype", "primarysight", "primarygrip", "primaryunderbarrel",
    "primarybarrel", "secondaryweapon", "secondaryweapontype", "secondarysight", "secondarygrip",
    "secondaryunderbarrel", "secondarybarrel", "secondarygadget",
]

INDEXED = ["operator_id", "map_id", "matchid", "gamemode", "skillrank"]


def column_lookup_map():
    """{round_performance column: lookup table} for every normalized column."""
    out = {SKILLRANK[0]: SKILLRANK[1]}
    for table, cols in LOOKUPS.items():
        for c in cols:
            out[c] = table
    return out


def already_migrated(cur):
    cur.execute(
        "SELECT c.relkind FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = 'public' AND c.relname = 'round_performance'"
    )
    row = cur.fetchone()
    return row is not None and row[0] == "v"   # 'v' = view


def create_and_seed_lookups(cur):
    for table, cols in LOOKUPS.items():
        cur.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {table} (
                id    SMALLSERIAL PRIMARY KEY,
                name  TEXT NOT NULL UNIQUE
            )
            """
        )
        union = " UNION ".join(
            f"SELECT DISTINCT {c} AS v FROM round_performance WHERE {c} IS NOT NULL"
            for c in cols
        )
        cur.execute(
            f"INSERT INTO {table} (name) SELECT v FROM ({union}) s "
            f"ON CONFLICT (name) DO NOTHING"
        )
        cur.execute(f"SELECT COUNT(*) FROM {table}")
        print(f"  {table:<24} {cur.fetchone()[0]:>3} values  <- {', '.join(cols)}")

    # rp_weapons additionally links to the real weapons encyclopedia where a name resolves.
    # Nullable on purpose: 'Shield' has no encyclopedia row at all and 'HK417' does not match by
    # name, and inventing a link for either would be the same class of error issue #169 fixed.
    cur.execute(
        "ALTER TABLE rp_weapons ADD COLUMN IF NOT EXISTS weapon_id INTEGER REFERENCES weapons(id)"
    )
    cur.execute(
        """
        UPDATE rp_weapons rw SET weapon_id = w.id
        FROM weapons w
        WHERE regexp_replace(LOWER(w.name), '[^a-z0-9]', '', 'g')
            = regexp_replace(LOWER(rw.name), '[^a-z0-9]', '', 'g')
          AND rw.weapon_id IS DISTINCT FROM w.id
        """
    )
    cur.execute("SELECT COUNT(*) FILTER (WHERE weapon_id IS NOT NULL), COUNT(*) FROM rp_weapons")
    linked, total = cur.fetchone()
    cur.execute("SELECT name FROM rp_weapons WHERE weapon_id IS NULL ORDER BY name")
    unlinked = [r[0] for r in cur.fetchall()]
    print(f"  rp_weapons -> weapons encyclopedia: {linked}/{total} linked; "
          f"unlinked (kept, not guessed): {unlinked}")


def assert_full_coverage(cur):
    """Every non-NULL value in every normalized column must resolve. db/CLAUDE.md records an
    incident where 18.8% of rows silently went NULL on exactly this kind of name matching, so
    this hard-fails rather than letting the rebuild drop data."""
    problems = []
    for col, table in column_lookup_map().items():
        cur.execute(
            f"SELECT COUNT(*) FROM round_performance rp "
            f"LEFT JOIN {table} l ON l.name = rp.{col} "
            f"WHERE rp.{col} IS NOT NULL AND l.name IS NULL"
        )
        missing = cur.fetchone()[0]
        if missing:
            problems.append(f"{col} -> {table}: {missing} rows unresolved")
    if problems:
        raise SystemExit("COVERAGE FAILURE, refusing to rebuild:\n  " + "\n  ".join(problems))
    print("  coverage: every non-NULL value in all 19 columns resolves")


def attach_id_sequence(cur):
    """Give round_performance_data.id an owned sequence positioned past the highest existing id.

    Idempotent: safe to call against an already-fixed table. Separate from rebuild() so a database
    migrated before this was added can be repaired without another rebuild.
    """
    cur.execute("CREATE SEQUENCE IF NOT EXISTS round_performance_data_id_seq")
    cur.execute(
        "ALTER TABLE round_performance_data "
        "ALTER COLUMN id SET DEFAULT nextval('round_performance_data_id_seq')"
    )
    cur.execute("ALTER SEQUENCE round_performance_data_id_seq OWNED BY round_performance_data.id")
    cur.execute(
        "SELECT setval('round_performance_data_id_seq', COALESCE((SELECT MAX(id) "
        "FROM round_performance_data), 0) + 1, false)"
    )


def rebuild(cur):
    col_map = column_lookup_map()
    selects = [f"rp.{c}" for c in PASSTHROUGH]
    joins = []
    for i, (col, table) in enumerate(col_map.items()):
        alias = f"l{i}"
        selects.append(f"{alias}.id AS {col}_id")
        joins.append(f"LEFT JOIN {table} {alias} ON {alias}.name = rp.{col}")

    cur.execute(
        f"CREATE TABLE round_performance_data AS "
        f"SELECT {', '.join(selects)} FROM round_performance rp {' '.join(joins)}"
    )
    cur.execute("SELECT COUNT(*) FROM round_performance_data")
    print(f"  rebuilt: {cur.fetchone()[0]:,} rows")

    cur.execute("ALTER TABLE round_performance_data ADD PRIMARY KEY (id)")
    # CTAS copies values but NOT the BIGSERIAL default, so the rebuilt table would have no
    # sequence and the next INSERT would fail on a NOT NULL id. Re-attach one, positioned past
    # the highest existing id.
    attach_id_sequence(cur)
    for col, table in col_map.items():
        cur.execute(
            f"ALTER TABLE round_performance_data "
            f"ADD CONSTRAINT fk_rpd_{col} FOREIGN KEY ({col}_id) REFERENCES {table}(id)"
        )
    cur.execute(
        "ALTER TABLE round_performance_data ADD CONSTRAINT fk_rpd_map "
        "FOREIGN KEY (map_id) REFERENCES maps(id)"
    )
    cur.execute(
        "ALTER TABLE round_performance_data ADD CONSTRAINT fk_rpd_operator "
        "FOREIGN KEY (operator_id) REFERENCES operators(id)"
    )
    # idx_rp_haswon is deliberately NOT recreated: haswon is 49/51 selectivity and the planner
    # chose a Seq Scan over it for every representative query shape (issue #170).
    for col in INDEXED:
        target = f"{col}_id" if col in col_map else col
        cur.execute(
            f"CREATE INDEX idx_rpd_{col} ON round_performance_data({target})"
        )
    print(f"  PK + {len(col_map) + 2} FKs + {len(INDEXED)} indexes built")


def swap_and_create_view(cur):
    col_map = column_lookup_map()
    # The CTAS already built the table under its final name, so the swap is just: drop the old
    # table, then create the view that takes over the public name. Both inside one transaction.
    cur.execute("DROP TABLE round_performance")

    projections, joins = [], []
    alias_of = {}
    for i, (col, table) in enumerate(col_map.items()):
        alias = f"l{i}"
        alias_of[col] = alias
        joins.append(f"LEFT JOIN {table} {alias} ON {alias}.id = rp.{col}_id")
    for col in VIEW_COLUMN_ORDER:
        if col in alias_of:
            projections.append(f"{alias_of[col]}.name AS {col}")
        else:
            projections.append(f"rp.{col}")

    cur.execute(
        f"CREATE VIEW round_performance AS "
        f"SELECT {', '.join(projections)} FROM round_performance_data rp {' '.join(joins)}"
    )
    print(f"  view round_performance created ({len(VIEW_COLUMN_ORDER)} columns)")


def main():
    conn = psycopg2.connect(os.environ["DATABASE_URL"])
    try:
        cur = conn.cursor()
        if already_migrated(cur):
            print("round_performance is already a view -- nothing to do.")
            return

        cur.execute("SELECT pg_size_pretty(pg_total_relation_size('round_performance'))")
        print(f"before: {cur.fetchone()[0]} total\n")

        print("lookup tables:")
        create_and_seed_lookups(cur)
        assert_full_coverage(cur)

        print("\nrebuild:")
        rebuild(cur)
        swap_and_create_view(cur)

        if DRY_RUN:
            conn.rollback()
            print("\n--dry-run: rolled back, nothing changed.")
            return

        conn.commit()
        cur.execute("ANALYZE round_performance_data")
        conn.commit()
        cur.execute(
            "SELECT pg_size_pretty(pg_total_relation_size('round_performance_data')), "
            "       pg_size_pretty(SUM(pg_total_relation_size(oid))) "
            "FROM pg_class WHERE relname LIKE 'rp\\_%' AND relkind = 'r'"
        )
        rpd, lookups = cur.fetchone()
        print(f"\nafter: {rpd} total (+ {lookups} of lookup tables)")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
