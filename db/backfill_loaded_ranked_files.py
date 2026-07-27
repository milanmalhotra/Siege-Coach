"""
One-time backfill: seeds loaded_ranked_files with the ranked CSV file already ingested into
round_performance before the idempotence guard (issue #111) existed, so the next
`python db/load.py` run doesn't treat it as new and double-insert it.

As of 2026-07-27, exactly one file has ever been loaded: datadump_s5-000.csv (4,000,000 rows,
verified via `SELECT COUNT(*) FROM round_performance`). Run once, after db/schema.sql has
created the loaded_ranked_files table:
    venv/Scripts/python db/backfill_loaded_ranked_files.py
"""

from load import get_conn

EXPECTED_ROWS = 4_000_000
EXPECTED_FILENAME = "datadump_s5-000.csv"


def backfill_loaded_ranked_files(cur):
    cur.execute("SELECT COUNT(*) FROM round_performance")
    actual_rows = cur.fetchone()[0]
    if actual_rows != EXPECTED_ROWS:
        raise RuntimeError(
            f"round_performance has {actual_rows:,} rows, expected exactly {EXPECTED_ROWS:,} "
            f"({EXPECTED_FILENAME} only) -- this backfill assumes a single already-loaded file "
            "and would mis-record history if more files were loaded since issue #111 was filed. "
            "Investigate before backfilling."
        )
    cur.execute(
        "INSERT INTO loaded_ranked_files (filename, row_count) VALUES (%s, %s) "
        "ON CONFLICT (filename) DO NOTHING",
        (EXPECTED_FILENAME, actual_rows),
    )
    return cur.rowcount


def main():
    conn = get_conn()
    conn.autocommit = False
    cur = conn.cursor()
    try:
        inserted = backfill_loaded_ranked_files(cur)
        conn.commit()
        print(f"Backfilled {inserted} row(s) into loaded_ranked_files.")
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()


if __name__ == "__main__":
    main()
