"""Coaching-signal agent: answers questions about a player's weakest map, gunfight/duel
win rate, holding-vs-swinging positioning approach, shot-accuracy trend, or recoil control --
deterministic lookups against get_coaching_signals()'s replay-derived data, never routed
through the Impact Score evaluation path.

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
    "accuracy_trend": "Not enough replay data yet to show {u}'s accuracy trend.",
    "recoil_control": ("Not enough recoil data yet for {u}: the replays on record predate "
                       "per-shot aim data, or too few rounds carry it."),
}

# The dict key get_coaching_signals() actually returns each stat_type's data under, when it
# differs from the classification's own stat_type name.
_SIGNAL_KEYS = {"weakest_map": "map_accuracy", "accuracy_trend": "shot_accuracy"}

# Canonical order, independent of whichever side's rounds happened to come first
# chronologically in get_coaching_signals()'s by_side dict.
_SIDE_ORDER = ["Attacker", "Defender"]

# What each stat_type's rows are actually broken down by. A question can name a map or a side
# that the rows do not carry, and nothing upstream drops that word before the narration model
# sees it -- so without this the model states real numbers under a scope no query applied.
_ROW_SHAPES = {
    "weakest_map": "one row per map, weakest first, counting rounds from both sides",
    "accuracy_trend": "one row per side, counting rounds on every map",
    "first_shooter_win_rate": "a single total, counting engagements on every map and both sides",
    "positioning_approach": "a single total, counting engagements on every map and both sides",
    "recoil_control": "one row per side, counting bursts on every map",
}

_SCOPE_NOTE = (
    "Note: these rows are {shape}, drawn from every match this player has recorded. Nothing "
    "here is filtered by opponent, playlist, or date. If the question names a scope these rows "
    "do not carry, say plainly that these are the player's overall numbers -- never restate a "
    "figure as though it described that map, side, operator, or period."
)


_WEAKEST_MAP_METRIC_NOTE = (
    "Each map's \"score\" blends how often the player wins there with how well they shoot "
    "there, and pulls both toward their overall form in proportion to how little data backs "
    "that map -- so a map they played once cannot top or bottom the list on one result. Say "
    "which of the two is actually dragging a map down, using its win_rate and accuracy. Never "
    "describe the score itself as a percentage of anything."
)

_NARROW_MARGIN_NOTE = (
    "The bottom maps are close enough together that no single one is clearly the worst. Say "
    "that plainly and name them as a group. Do not use margin language -- no \"by a wide "
    "margin\", no \"clearly\", no \"by far\"."
)

_RECOIL_NOTE = (
    "Recoil rows: avg_abs_vertical_drift_deg is how far the aim moved, in degrees, from the "
    "first bullet of a burst to the last, averaged over bursts of two or more bullets; this "
    "is the drift figure to quote, always as a number of degrees and never by its column name. "
    "avg_vertical_drift_deg is the same drift with its sign: "
    "never quote it, only use it to say whether the muzzle tends to rise (positive, so pull "
    "down harder) or dip (negative). avg_spread_deg is "
    "how scattered the bullets were around the burst's own center. median_first_pitch_deg is "
    "where the crosshair sat when the first bullet left; a value well below about -10 over "
    "many rounds means the crosshair sits too low, but vertical play through floors and "
    "hatches is legitimate in Siege, so treat this as a tendency over rounds, never a "
    "verdict on one fight. tap_ratio is the share of single-bullet bursts as a 0-1 fraction; "
    "quote it as written, never as a percentage. trend compares "
    "the player's recent rounds with their earlier ones on the size of the drift regardless "
    "of direction; improving means the aim ends a burst closer to where it started, and "
    "dragging the muzzle further below the start point is not improvement. "
    "ray_coverage_pct is the share of shots that could be attributed to a shooter; when it "
    "is under 80, say the numbers rest on only roughly that share of shots. "
    "Quote the drift and the trend for each side and at most one other figure; do not walk "
    "through every column. A spray chart per weapon is shown beside this text, so do not "
    "describe individual bursts. "
    "There is no reference for what a good number is yet: never give a grade, a score, a "
    "percentile, or a comparison with other players."
)


_FIRST_SHOOTER_METRIC_NOTE = (
    "These count duels, not rounds. A row is one engagement between two players, and the win "
    "rate is the share of those duels the player won -- not a round win rate, not a team win "
    "rate, and not an opening-kill or first-blood rate. Shooting first in a duel is not the "
    "same as getting the first kill of a round. Nothing here records who won the round, so "
    "never say the player's team won or lost a round at any rate. If the question asks for an "
    "opening-kill rate or a round win rate, say plainly that this data does not carry it."
)


def scope_note(stat_type: str, clear_weakest: Optional[bool] = None) -> Optional[str]:
    shape = _ROW_SHAPES.get(stat_type)
    if not shape:
        return None
    note = _SCOPE_NOTE.format(shape=shape)
    if stat_type == "weakest_map":
        note += " " + _WEAKEST_MAP_METRIC_NOTE
        if clear_weakest is False:
            note += " " + _NARROW_MARGIN_NOTE
    if stat_type == "recoil_control":
        note += " " + _RECOIL_NOTE
    if stat_type == "first_shooter_win_rate":
        note += " " + _FIRST_SHOOTER_METRIC_NOTE
    return note


def _shape_rows(stat_type: str, signal) -> List[dict]:
    if stat_type == "weakest_map":
        # signal is already map_accuracy: every qualifying map, ascending by accuracy
        # (weakest first) -- issue #206, superseding the unshipped part of #137/#138.
        return signal
    if stat_type == "accuracy_trend":
        # signal is shot_accuracy: {side: {"average", "trend", "rounds"}}, only sides with
        # >= 1 round present -- a computed improving/declining/stable trend that existed in
        # the data layer but no agent ever shaped into rows a UI could render (issue #214).
        return [
            {"side": side, "accuracy": signal[side]["average"],
             "trend": signal[side]["trend"], "rounds": signal[side]["rounds"]}
            for side in _SIDE_ORDER if side in signal
        ]
    if stat_type == "first_shooter_win_rate":
        return [{
            "shot_first_win_rate": signal["first_shooter"]["win_rate"],
            "shot_first_engagements": signal["first_shooter"]["engagements"],
            "not_shot_first_win_rate": signal["not_first_shooter"]["win_rate"],
            "not_shot_first_engagements": signal["not_first_shooter"]["engagements"],
        }]
    if stat_type == "recoil_control":
        return [
            {"side": side, **signal["by_side"][side], "ray_coverage_pct": signal["ray_coverage_pct"]}
            for side in _SIDE_ORDER if side in signal["by_side"]
        ]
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
    Handles stat_types "weakest_map", "first_shooter_win_rate", "positioning_approach",
    "accuracy_trend", and "recoil_control" -- single-player only, 100% local Postgres via
    get_coaching_signals(), never touches the external r6data API (mirrors
    answer_match_history()'s scoping in match_detail.py). Never raises -- matches every other
    live-data function's contract in this codebase.

    "weakest_map"'s rows are get_coaching_signals()'s map_accuracy: every map with enough
    rounds played, ascending by accuracy (weakest first), not just the single worst one
    (issue #206) -- one row is unactionable without the player's other maps for scale.

    "accuracy_trend"'s rows are get_coaching_signals()'s shot_accuracy, one row per side with
    at least 1 round present, in canonical Attacker-then-Defender order (issue #214) -- a
    genuinely computed improving/declining/stable trend that previously reached only the
    evaluation explanation's LLM prompt, never a player-visible answer of its own.

    "recoil_control"'s rows are get_coaching_signals()'s recoil_control, one row per side with
    at least one burst present, in canonical Attacker-then-Defender order. "recoil_control"
    also returns "spray" (get_coaching_signals()'s recoil_control["spray"], or None) beside rows.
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
    signal_key = _SIGNAL_KEYS.get(stat_type, stat_type)
    signals = get_coaching_signals(username)
    signal = signals.get(signal_key) if signals else None

    if not signal:
        return {
            "sql": None, "rows": [], "retries": 0, "source": "replay_coaching_signal",
            "error": _NO_DATA_MESSAGES[stat_type].format(u=username),
        }

    result = {"sql": None, "rows": _shape_rows(stat_type, signal), "error": None,
              "retries": 0, "source": "replay_coaching_signal",
              "narration_context_note": scope_note(
                  stat_type, signals.get("clear_weakest_map"))}
    if stat_type == "recoil_control":
        # Per-weapon burst paths for the spray card. Kept out of rows so the narration prompt
        # never sees a coordinate.
        result["spray"] = signal.get("spray")
    return result
