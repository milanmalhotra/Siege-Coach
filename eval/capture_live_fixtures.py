"""
One-time (or occasional-refresh) capture script: hits the real r6data API for each
(username, platform, stat_type) combination the snapshot-based live eval cases need, and
writes the raw response JSON to eval/live_fixtures/. Run manually whenever you want to refresh
the snapshots -- NOT part of the regular eval run.

Usage: python eval/capture_live_fixtures.py
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
FIXTURES_DIR = ROOT / "eval" / "live_fixtures"

import siege_coach_backend.clients.r6data_client as live_client

TARGETS = [
    ("greasyjam", "uplay", "stats", lambda u, p: live_client.fetch_stats(u, p, platform_family="pc")),
    ("greasyjam", "uplay", "operator_stats", live_client.fetch_operator_stats),
    ("greasyjam", "uplay", "account_info", live_client.fetch_account_info),
    ("greasyjam", "uplay", "ban_status", live_client.fetch_is_banned),
    ("greasyjam", "uplay", "season_history", live_client.fetch_seasons_stats),
    ("xquiset", "uplay", "stats", lambda u, p: live_client.fetch_stats(u, p, platform_family="pc")),
    ("xquiset", "uplay", "operator_stats", live_client.fetch_operator_stats),
    # Issue #154: career_stats reads the same season_history payload as this fetch --
    # xquiset's is needed to reseed live_compare_greasyjam_xquiset_overall's ground truth.
    ("xquiset", "uplay", "season_history", live_client.fetch_seasons_stats),
]


def main():
    FIXTURES_DIR.mkdir(exist_ok=True)
    for username, platform, stat_type, fetch in TARGETS:
        print(f"Fetching {username}/{platform}/{stat_type}...", end=" ", flush=True)
        raw = fetch(username, platform)
        out_path = FIXTURES_DIR / f"{username}_{platform}_{stat_type}.json"
        out_path.write_text(json.dumps(raw, indent=2))
        print(f"wrote {out_path}")


if __name__ == "__main__":
    main()
