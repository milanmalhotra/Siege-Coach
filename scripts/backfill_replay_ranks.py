"""
Backfills rank-at-match-time for any match still inside r6data's rolling history window
(RANK_HISTORY_WINDOW_DAYS, rank_enrichment.py) that hasn't been resolved yet -- covers matches
ingested before this feature shipped,
and retries any (match, player) pair a prior enrichment pass couldn't resolve (private profile,
r6data timeout, etc). Safely re-runnable at any time; a second run against fully-resolved data
reports resolved=0, unresolved=0.

Usage: venv/Scripts/python scripts/backfill_replay_ranks.py
"""

from dotenv import load_dotenv

from siege_coach_backend.config.logging_config import configure_logging
from siege_coach_backend.data.rank_enrichment import enrich_ranks

load_dotenv()
configure_logging()

summary = enrich_ranks()
print(f"resolved:   {summary['resolved']} (match, player) pairs")
print(f"unresolved: {summary['unresolved']} (left NULL -- eligible for retry next run)")
