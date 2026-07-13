"""
Issue #58 backfill: re-derives every stored match's round stats and engagements from
replay_matches.raw_response using the current derivation functions (kills from gameEvents,
deaths from deathTimings), and stamps parser_version. Safely re-runnable at any time -- e.g.
after a future derivation fix, or after hybrid re-ingestion refreshes old raw_responses.
Matches without a stored raw_response (pre-v3.18) cannot be re-derived locally; they are
skipped and counted.

Usage: venv/Scripts/python scripts/rederive_replays.py
"""

from dotenv import load_dotenv

from siege_coach_backend.config.logging_config import configure_logging
from siege_coach_backend.data.replay_ingest import rederive_stored_matches

load_dotenv()
configure_logging()

summary = rederive_stored_matches()
print(f"re-derived: {summary['rederived']} matches")
print(f"skipped (no stored raw_response): {summary['skipped_no_raw']}")
print(f"failed: {summary['failed']}")
