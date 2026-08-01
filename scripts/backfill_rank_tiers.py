"""
Seeds rank_tiers and ranks.tier_id (issue #169) from the already-loaded `ranks` table, then
re-runs db/schema.sql's guarded DO block so the round_performance.skillrank foreign key is added
once the tier list exists. Derives everything from the database -- no r6data API call, unlike a
full db/load_encyclopedia_from_api.py run. Safely re-runnable at any time.

Usage: venv/Scripts/python scripts/backfill_rank_tiers.py
"""

import os
import sys
from pathlib import Path

import psycopg2
from dotenv import load_dotenv

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "db"))

from load_encyclopedia_from_api import load_rank_tiers  # noqa: E402

load_dotenv()

SCHEMA_PATH = Path(__file__).resolve().parent.parent / "db" / "schema.sql"

conn = psycopg2.connect(os.environ["DATABASE_URL"])
try:
    cur = conn.cursor()
    schema_sql = SCHEMA_PATH.read_text(encoding="utf-8")

    # First pass creates rank_tiers (and skips the FK, since the table is still empty).
    cur.execute(schema_sql)
    conn.commit()

    load_rank_tiers(cur)
    conn.commit()

    # Second pass attaches fk_rp_skillrank now that rank_tiers is populated.
    cur.execute(schema_sql)
    conn.commit()

    cur.execute("SELECT 1 FROM pg_constraint WHERE conname = 'fk_rp_skillrank'")
    print("fk_rp_skillrank:", "attached" if cur.fetchone() else "NOT attached")
finally:
    conn.close()
