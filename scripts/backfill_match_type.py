"""
Backfills replay_matches.match_type for matches ingested before that column existed, from each
match's stored raw_response. Safely re-runnable at any time.

Usage: venv/Scripts/python scripts/backfill_match_type.py
"""

from dotenv import load_dotenv

from siege_coach_backend.config.logging_config import configure_logging
from siege_coach_backend.data.replay_ingest import backfill_match_type

load_dotenv()
configure_logging()

summary = backfill_match_type()
print(f"updated: {summary['updated']} matches")
print(f"skipped (no stored raw_response): {summary['skipped_no_raw']}")
