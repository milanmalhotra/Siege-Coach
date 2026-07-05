"""
One-time backfill: repairs round_performance rows whose map_id was NULL because their raw
map code (FAVELAS, PLANE, BARTLETT_U.) didn't match any encyclopedia map safename at load
time -- 752,714 of 4,000,000 rows (18.8%), found during the 2026-07-05 ground-truth audit.

Run once, after db/load_encyclopedia_from_api.py has loaded the corrected maps table
(including the Bartlett University override row):
    venv/Scripts/python db/backfill_map_ids.py
"""

from load import MAP_ALIASES, get_conn

# Same mapping load.py's resolve_map() uses for future loads (Task 8) -- reused here, not
# redefined, so the two can never drift out of sync.
BACKFILL_MAP_CODES = MAP_ALIASES


def backfill_map_ids(cur):
    total = 0
    for raw_code, safename in BACKFILL_MAP_CODES.items():
        cur.execute(
            """
            UPDATE round_performance
            SET map_id = (SELECT id FROM maps WHERE safename = %s)
            WHERE map_id IS NULL AND mapname_raw = %s
            """,
            (safename, raw_code),
        )
        print(f"  {raw_code} -> {safename}: {cur.rowcount} rows")
        total += cur.rowcount
    return total


def main():
    conn = get_conn()
    conn.autocommit = False
    cur = conn.cursor()
    try:
        total = backfill_map_ids(cur)
        conn.commit()
        print(f"Backfilled {total} rows.")
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()


if __name__ == "__main__":
    main()
