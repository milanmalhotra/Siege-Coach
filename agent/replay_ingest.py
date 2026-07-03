"""
Pure derivation logic for match replay data (Phase 3.5.5): turns one round's raw r6data
replay analysis into the specific metrics Siege Coach tracks over time (shot accuracy,
engagement first-shooter/winner). No DB/API/LLM calls here -- unit-testable in isolation,
mirrors evaluation.py's pure-function pattern.
"""

from collections import Counter
from typing import List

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
