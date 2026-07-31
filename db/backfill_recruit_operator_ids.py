"""
One-time backfill: repairs round_performance rows whose operator_id was NULL because their
raw value was one of the five '<UNIT>-RESERVE' codes -- the pre-Y9S2 generic Recruit --
which resolve_operator() had no handling for. 55,533 of 4,000,000 rows (1.4%), split
25,158 attacker / 30,375 defender, found by the 2026-07 audit (issue #112).

Each row resolves by its own role column to one of the two side-split synthetic operator
rows ('Recruit (Attacker)' / 'Recruit (Defender)') -- never to Striker/Sentry (the Y9S2
Recruit replacements) or the catalog's bare 'recruit' row. The script inserts those two
rows itself if missing (same tuples the encyclopedia loader installs), so it needs no
prior API load:
    venv/Scripts/python db/backfill_recruit_operator_ids.py
"""

from load import RECRUIT_SAFENAMES, get_conn
from load_encyclopedia_from_api import RECRUIT_ROWS

# Same mapping load.py's resolve_operator() uses for future loads -- reused here, not
# redefined, so the two can never drift out of sync (the backfill_map_ids precedent).
ROLE_TO_SAFENAME = RECRUIT_SAFENAMES


def ensure_recruit_rows(cur):
    """Installs the encyclopedia loader's own Recruit override rows if absent."""
    for row in RECRUIT_ROWS:
        cur.execute(
            """
            INSERT INTO operators
                (name, safename, realname, birthplace, age, date_of_birth,
                 season_introduced, health, speed, unit, country_code, roles, side)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (safename) DO NOTHING
            """,
            row,
        )


def backfill_recruit_operator_ids(cur):
    total = 0
    for role, safename in ROLE_TO_SAFENAME.items():
        cur.execute(
            """
            UPDATE round_performance
            SET operator_id = (SELECT id FROM operators WHERE safename = %s)
            WHERE operator_id IS NULL AND operator_raw LIKE '%%-RESERVE' AND role = %s
            """,
            (safename, role),
        )
        print(f"  {role} -> {safename}: {cur.rowcount} rows")
        total += cur.rowcount
    return total


def main():
    conn = get_conn()
    conn.autocommit = False
    cur = conn.cursor()
    try:
        ensure_recruit_rows(cur)
        total = backfill_recruit_operator_ids(cur)
        cur.execute(
            "SELECT COUNT(*) FROM round_performance "
            "WHERE operator_id IS NULL AND operator_raw LIKE '%-RESERVE'"
        )
        remaining = cur.fetchone()[0]
        conn.commit()
        print(f"Backfilled {total} rows; {remaining} *-RESERVE rows still NULL.")
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()


if __name__ == "__main__":
    main()
