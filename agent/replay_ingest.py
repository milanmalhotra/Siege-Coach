"""
Match replay ingestion (Phase 3.5.5). derive_operator_round_stats()/derive_engagements() are
pure functions (no DB/API/LLM calls, mirrors evaluation.py's pattern) that turn one round's raw
r6data replay analysis into the specific metrics Siege Coach tracks over time (shot accuracy,
engagement first-shooter/winner). scan_match_folders()/plan_ingestion() are also pure. Everything
else in this file (get_conn, _ingest_one_folder, sync_replays) does real DB/filesystem/API work.
"""

import os
from collections import Counter
from pathlib import Path
from typing import List, Optional, Set

import psycopg2

import live_client

ENGAGEMENT_WINDOW_SECS = 5.0


def derive_operator_round_stats(round_data: dict) -> List[dict]:
    """
    Given one round's raw dict (round_data["analysis"] must contain "players", "shots",
    "hits"), returns one row per player: {"username", "operator", "side", "shots_fired",
    "shots_hit", "shot_accuracy_pct", "kills", "deaths"}.
    A single bullet connecting can appear twice in "hits" (once as a DBNO event, once as the
    kill-confirmation) with identical shooterIndex/victimIndex/shotTimeSecs -- these are
    deduplicated to one shot before counting shots_hit/kills/deaths, so nothing is double-counted.
    """
    analysis = round_data["analysis"]
    players = analysis["players"]
    shots_fired = Counter(s["playerIndex"] for s in analysis["shots"])

    distinct_hits = {
        (h["shooterIndex"], h["victimIndex"], h["shotTimeSecs"]) for h in analysis["hits"]
    }
    shots_hit = Counter(shooter for shooter, _, _ in distinct_hits)

    distinct_kills = {
        (h["shooterIndex"], h["victimIndex"], h["shotTimeSecs"])
        for h in analysis["hits"] if h["isKill"]
    }
    kills = Counter(shooter for shooter, _, _ in distinct_kills)
    deaths = Counter(victim for _, victim, _ in distinct_kills)

    rows = []
    for p in players:
        idx = p["playerIndex"]
        fired = shots_fired.get(idx, 0)
        hit = shots_hit.get(idx, 0)
        rows.append({
            "username": p["username"],
            "operator": p["operator"],
            "side": "Attacker" if p["isAttacker"] else "Defender",
            "shots_fired": fired,
            "shots_hit": hit,
            "shot_accuracy_pct": round(hit / fired * 100, 2) if fired > 0 else None,
            "kills": kills.get(idx, 0),
            "deaths": deaths.get(idx, 0),
        })
    return rows


def derive_engagements(round_data: dict, window_secs: float = ENGAGEMENT_WINDOW_SECS) -> List[dict]:
    """
    Given one round's raw dict, returns one row per kill: {"player_a" (shooter), "player_b"
    (victim), "first_shooter", "winner", "outcome"}.
    "first_shooter" is a DERIVED HEURISTIC, not a value r6data provides directly: it compares
    both players' shot timestamps in the window_secs before the killing shot and picks
    whichever fired first. If the victim has no shots in that window at all, the shooter is
    considered first (no return fire detected). Only validated against the one fixture match
    used in this file's tests so far -- treat as approximate, not authoritative.
    """
    analysis = round_data["analysis"]
    players = {p["playerIndex"]: p["username"] for p in analysis["players"]}

    shots_by_player = {}
    for s in analysis["shots"]:
        shots_by_player.setdefault(s["playerIndex"], []).append(s["timeInSeconds"])

    distinct_kills = {
        (h["shooterIndex"], h["victimIndex"], h["shotTimeSecs"])
        for h in analysis["hits"] if h["isKill"]
    }

    engagements = []
    for shooter_idx, victim_idx, shot_time in distinct_kills:
        window_start = shot_time - window_secs
        shooter_shots = [t for t in shots_by_player.get(shooter_idx, []) if window_start <= t <= shot_time]
        victim_shots = [t for t in shots_by_player.get(victim_idx, []) if window_start <= t <= shot_time]

        shooter_first_shot = min(shooter_shots) if shooter_shots else shot_time
        victim_first_shot = min(victim_shots) if victim_shots else None

        if victim_first_shot is not None:
            outcome = "shooter_won_after_return_fire"
            first_shooter = players[victim_idx] if victim_first_shot < shooter_first_shot else players[shooter_idx]
        else:
            outcome = "shooter_won_no_return_fire"
            first_shooter = players[shooter_idx]

        engagements.append({
            "player_a": players[shooter_idx],
            "player_b": players[victim_idx],
            "first_shooter": first_shooter,
            "winner": players[shooter_idx],
            "outcome": outcome,
        })
    return engagements


def scan_match_folders(replay_dir: Path) -> List[Path]:
    """Returns all match subfolders under replay_dir, sorted by name -- which sorts
    chronologically given the real "Match-<timestamp>-<session-id>" naming convention."""
    if not replay_dir.exists():
        return []
    return sorted(p for p in replay_dir.iterdir() if p.is_dir() and p.name.startswith("Match-"))


def plan_ingestion(folders: List[Path], already_seen: Set[str], is_first_run: bool) -> List[dict]:
    """
    Pure decision logic, no DB/API/filesystem access: given the folders found, the set of
    folder names already recorded in ingested_replays, and whether this is the very first
    run ever, returns one {"folder": Path, "action": "skip_backlog"|"ingest"} entry per
    folder not already seen. On the first run ever, every folder is skipped as backlog
    (never uploaded) to preserve the full replay-storage quota for matches going forward.
    """
    plan = []
    for folder in folders:
        if folder.name in already_seen:
            continue
        action = "skip_backlog" if is_first_run else "ingest"
        plan.append({"folder": folder, "action": action})
    return plan


def get_conn():
    url = os.getenv("DATABASE_URL", "postgresql://localhost/siege_coach")
    return psycopg2.connect(url)


def _ingest_one_folder(conn, folder: Path) -> None:
    """
    Uploads, derives, and persists one match folder. The entire body after the empty-folder
    check is wrapped in one try/except -- not just the upload call -- so a malformed API
    response (unexpected key) or a DB error partway through inserting rows also gets caught,
    rolled back, and recorded as 'failed' (so it's retried next launch), rather than
    propagating out and silently aborting every other folder still queued in this run.
    """
    cur = conn.cursor()
    round_files = sorted(folder.glob("*.rec"))
    if not round_files:
        cur.execute(
            """
            INSERT INTO ingested_replays (folder_name, status)
            VALUES (%s, 'failed')
            ON CONFLICT (folder_name) DO UPDATE
                SET status = EXCLUDED.status, match_id = NULL, processed_at = now()
            """,
            (folder.name,),
        )
        conn.commit()
        return

    try:
        response = live_client.upload_replay(round_files)

        match_id = response["matchID"]
        match_meta = response["match"]
        cur.execute(
            """
            INSERT INTO replay_matches (match_id, played_at, map, mode, rounds_count)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (match_id) DO NOTHING
            """,
            (match_id, match_meta.get("started_at_utc"), match_meta.get("map"),
             match_meta.get("mode"), match_meta.get("rounds_count")),
        )

        for round_number, round_data in enumerate(response["rounds"]):
            for row in derive_operator_round_stats(round_data):
                cur.execute(
                    """
                    INSERT INTO replay_operator_round_stats
                        (match_id, round_number, username, operator, side, shots_fired,
                         shots_hit, shot_accuracy_pct, kills, deaths)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (match_id, round_number, row["username"], row["operator"], row["side"],
                     row["shots_fired"], row["shots_hit"], row["shot_accuracy_pct"],
                     row["kills"], row["deaths"]),
                )
            for eng in derive_engagements(round_data):
                cur.execute(
                    """
                    INSERT INTO replay_engagements
                        (match_id, round_number, player_a, player_b, first_shooter, winner, outcome)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    (match_id, round_number, eng["player_a"], eng["player_b"],
                     eng["first_shooter"], eng["winner"], eng["outcome"]),
                )

        cur.execute(
            """
            INSERT INTO ingested_replays (folder_name, status, match_id)
            VALUES (%s, 'success', %s)
            ON CONFLICT (folder_name) DO UPDATE
                SET status = EXCLUDED.status, match_id = EXCLUDED.match_id, processed_at = now()
            """,
            (folder.name, match_id),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        cur.execute(
            """
            INSERT INTO ingested_replays (folder_name, status)
            VALUES (%s, 'failed')
            ON CONFLICT (folder_name) DO UPDATE
                SET status = EXCLUDED.status, match_id = NULL, processed_at = now()
            """,
            (folder.name,),
        )
        conn.commit()


def sync_replays(replay_dir_str: Optional[str]) -> None:
    """
    Runs on every CLI launch before answer(). Never raises -- any failure is logged and does
    not prevent the caller from proceeding to answer the user's question.
    """
    if not replay_dir_str:
        return
    try:
        folders = scan_match_folders(Path(replay_dir_str))
        if not folders:
            return

        conn = get_conn()
        try:
            cur = conn.cursor()
            cur.execute("SELECT COUNT(*) FROM ingested_replays")
            is_first_run = cur.fetchone()[0] == 0

            # Deliberately excludes status='failed' -- a failed folder must be retried on a
            # future launch (network blip, transient error), not permanently skipped the way
            # a successful or backlog-skipped one is.
            cur.execute("SELECT folder_name FROM ingested_replays WHERE status != 'failed'")
            already_seen = {row[0] for row in cur.fetchall()}

            for item in plan_ingestion(folders, already_seen, is_first_run):
                if item["action"] == "skip_backlog":
                    cur.execute(
                        "INSERT INTO ingested_replays (folder_name, status) VALUES (%s, 'skipped_backlog')",
                        (item["folder"].name,),
                    )
                    conn.commit()
                else:
                    _ingest_one_folder(conn, item["folder"])
        finally:
            conn.close()
    except Exception as e:
        print(f"[replay ingestion skipped: {e}]")
