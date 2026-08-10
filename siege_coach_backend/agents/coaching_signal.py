"""Coaching-signal agent: answers questions about a player's weakest map, gunfight/duel
win rate, or holding-vs-swinging positioning approach -- deterministic lookups against
get_coaching_signals()'s replay-derived data, never routed through the Impact Score
evaluation path.

Before this existed, these three questions were misclassified as "evaluation" and returned an
unrelated operator's Impact Score breakdown as the structured answer -- the narration LLM
happened to pull the right signal into prose most of the time, but the structured "rows" a UI
would render were about the wrong thing entirely, and nothing guaranteed the narration LLM kept
rescuing it. (2026-07-24 domain/eval review, issues #100/#103/#104.)
"""

import logging
from typing import List, Optional

from siege_coach_backend.data.replay_ingest import get_coaching_signals

logger = logging.getLogger(__name__)

_NO_DATA_MESSAGES = {
    "weakest_map": "Not enough replay data yet to tell which map {u} is weakest on.",
    "first_shooter_win_rate": "Not enough engagement data yet to break down {u}'s gunfight win rate.",
    "positioning_approach": "Not enough positioning data yet for {u} (needs rec-parser-sourced replays).",
}


def _shape_rows(stat_type: str, signal) -> List[dict]:
    if stat_type == "weakest_map":
        # signal is already map_accuracy: every qualifying map, ascending by accuracy
        # (weakest first) -- issue #206, superseding the unshipped part of #137/#138.
        return signal
    if stat_type == "first_shooter_win_rate":
        return [{
            "shot_first_win_rate": signal["first_shooter"]["win_rate"],
            "shot_first_engagements": signal["first_shooter"]["engagements"],
            "not_shot_first_win_rate": signal["not_first_shooter"]["win_rate"],
            "not_shot_first_engagements": signal["not_first_shooter"]["engagements"],
        }]
    return [{
        "holding_win_rate": signal["holding"]["win_rate"],
        "holding_engagements": signal["holding"]["engagements"],
        "swinging_win_rate": signal["swinging"]["win_rate"],
        "swinging_engagements": signal["swinging"]["engagements"],
    }]


def answer_coaching_signal(question: str, classification: dict) -> dict:
    """
    Returns {"sql": None, "rows": [...], "error": str|None, "retries": 0,
             "source": "replay_coaching_signal"}.
    Handles stat_types "weakest_map", "first_shooter_win_rate", and "positioning_approach" --
    single-player only, 100% local Postgres via get_coaching_signals(), never touches the
    external r6data API (mirrors answer_match_history()'s scoping in match_detail.py). Never
    raises -- matches every other live-data function's contract in this codebase.

    "weakest_map"'s rows are get_coaching_signals()'s map_accuracy: every map with enough
    rounds played, ascending by accuracy (weakest first), not just the single worst one
    (issue #206) -- one row is unactionable without the player's other maps for scale.
    """
    usernames = classification.get("usernames") or []
    stat_type = classification.get("stat_type")

    if len(usernames) != 1:
        return {
            "sql": None, "rows": [], "retries": 0, "source": "replay_coaching_signal",
            "error": "This is only supported for one player at a time.",
        }

    username = usernames[0]
    # weakest_map's user-facing rows come from map_accuracy (the full ranked list, issue
    # #206) -- weakest_map itself stays a single dict, kept for narration/backward compat.
    signal_key = "map_accuracy" if stat_type == "weakest_map" else stat_type
    signals = get_coaching_signals(username)
    signal = signals.get(signal_key) if signals else None

    if not signal:
        return {
            "sql": None, "rows": [], "retries": 0, "source": "replay_coaching_signal",
            "error": _NO_DATA_MESSAGES[stat_type].format(u=username),
        }

    return {"sql": None, "rows": _shape_rows(stat_type, signal), "error": None,
            "retries": 0, "source": "replay_coaching_signal"}
