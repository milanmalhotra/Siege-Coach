"""
Backfills replay_matches.map / map_id for matches ingested before #169, when the column stored
r6-rec-parser's raw output verbatim -- an internal map code ("BorderY10") or a "Map(<numeric id>)"
placeholder -- rather than a real map name. Safely re-runnable at any time.

Usage: venv/Scripts/python scripts/backfill_replay_map.py
"""

from dotenv import load_dotenv

from siege_coach_backend.config.logging_config import configure_logging
from siege_coach_backend.data.replay_ingest import backfill_replay_map

load_dotenv()
configure_logging()

summary = backfill_replay_map()
print(f"updated:    {summary['updated']} matches")
print(f"unchanged:  {summary['unchanged']} (already resolved)")
print(f"unresolved: {summary['unresolved']} (map left NULL -- no name determinable)")
