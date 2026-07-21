"""
Issue #66 backfill: one-shot (re-)ingestion of every match folder needing it from
r6-rec-parser -- covers never-ingested folders, r6data-sourced legacy matches, and any future
r6-rec-parser version bump. Same trigger logic sync_replays_with_progress() runs on every
launch, just scriptable without a running server. Safely re-runnable at any time: an
up-to-date folder is simply skipped by the planner.

Usage: venv/Scripts/python scripts/reingest_local.py [replay_dir]
(replay_dir defaults to the R6_REPLAY_DIR environment variable, e.g. from .env)
"""

import os
import sys

from dotenv import load_dotenv

from siege_coach_backend.config.logging_config import configure_logging
from siege_coach_backend.data.replay_ingest import reingest_local_matches

load_dotenv()
configure_logging()

replay_dir = sys.argv[1] if len(sys.argv) > 1 else os.getenv("R6_REPLAY_DIR")
if not replay_dir:
    print("usage: reingest_local.py <replay_dir> (or set R6_REPLAY_DIR)")
    sys.exit(1)

summary = reingest_local_matches(replay_dir)
print(f"ingested={summary['ingested']} failed={summary['failed']}")
