"""Live-stats agent: fetches and shapes a specific player's current live r6data stats."""

import json
import logging
import re
from typing import Dict, List

from siege_coach_backend.clients.anthropic_client import ask_model
from siege_coach_backend.data.live_stats import DEFAULT_LIVE_PLATFORM, get_live_stats

logger = logging.getLogger(__name__)

SHAPE_SYSTEM_PROMPT = """You are given a list of data rows (JSON) and a natural-language
question about Rainbow Six Siege player stats. Select ONLY the row(s) that directly answer
the question -- e.g. if asked about the "most played" operator, return the single row with
the highest rounds_played/matches_played; if asked about a specific named operator, return
only that operator's row. If the question compares two players (rows will include a "player"
field), return one row per player -- the row from each player's data most relevant to the
comparison -- so both sides of the comparison are present in the result.

If rows include a "scope" field with both "current_season" and "career" values present, the
question has no season named and both a current-season snapshot and an all-time/career rollup
are candidates: prefer "career" row(s) UNLESS the question specifically needs rank, MMR, or
rank points -- those only exist on "current_season" rows (rank has no all-time equivalent), so
a rank/MMR question must pick a "current_season" row regardless of this preference.

Respond with ONLY a JSON array containing the selected row(s), no markdown fences, no
explanation. Copy each selected row EXACTLY as given -- do not add, remove, or modify any
field or value. If no row(s) clearly answer the question, return the full original list
unchanged."""

DEFAULT_SEASON_PLAYLIST = "ranked"  # "am I improving" in Siege almost always means ranked
SEASON_HISTORY_MAX_SEASONS = 5  # trend questions show the last N seasons, newest first

# An operator row carries two win rates and two play counts that routinely disagree (Ash wins
# 50% of rounds but 44.07% of matches), so prose saying only "win rate" cannot be reconciled
# with the panel beside it, which labels both.
OPERATOR_STATS_NARRATION_NOTE = (
    "Note: each operator row carries TWO different win rates and TWO different play counts. "
    "round_win_percent is the share of ROUNDS won and rounds_played counts rounds; "
    "match_win_percent is the share of MATCHES won and matches_played counts matches. They "
    "measure different things and often disagree. Whenever you state one, say which it is "
    "(\"round win rate\", \"match win rate\", \"rounds played\", \"matches played\"). Never "
    "write just \"win rate\" or \"games\", and never compare one operator's round win rate "
    "against another operator's match win rate."
)


def _canonical(row: dict) -> str:
    return json.dumps(row, sort_keys=True, default=str)


def shape_live_rows(question: str, rows: List[Dict]) -> List[Dict]:
    """
    Filters/sorts already-fetched live rows down to the one(s) that answer the question
    (e.g. "most played operator" -> the single top row), using ask_model() as a selection
    step -- never a computation step. Every returned row is validated against the original
    set; if the model invents or alters a value, or its output can't be parsed, this falls
    back to returning the original rows unchanged rather than trusting unverified output.
    """
    if len(rows) <= 1:
        return rows

    original_by_canonical = {_canonical(r) for r in rows}
    prompt = f"Question: {question}\n\nRows:\n{json.dumps(rows, default=str)}"

    try:
        raw = ask_model(prompt, system=SHAPE_SYSTEM_PROMPT)
        text = re.sub(r"^```(?:json)?\s*", "", raw.strip(), flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
        shaped = json.loads(text.strip())
        if not isinstance(shaped, list) or not shaped:
            return rows
        if not all(_canonical(r) in original_by_canonical for r in shaped):
            return rows  # model altered/invented a row -- don't trust it
        return shaped
    except Exception as e:
        logger.warning("shape_live_rows: model call/output failed (%s), "
                        "falling back to original rows", e)
        return rows


def answer_live(question: str, classification: dict) -> dict:
    """
    Returns {"sql": None, "rows": [...], "error": str|None, "retries": 0, "source": "live",
             "live_meta": {"usernames", "platform", "stat_type", "cache_hit", "stale",
                           "fetched_at", "platform_assumed"}}.
    Handles 1 or 2 usernames (2 = a comparison question); each returned row is tagged with a
    "player" field so a comparison's rows can be told apart. Never lets an exception escape --
    all failure modes fold into "error".
    For stat_type "season_history", rows are filtered to one playlist (the classification's
    "playlist" or DEFAULT_SEASON_PLAYLIST); zero matching rows is an error, never a
    mixed-playlist fallback. The filtered rows are then deterministically capped to each
    player's most recent SEASON_HISTORY_MAX_SEASONS seasons (newest first) and returned as-is,
    bypassing shape_live_rows() entirely -- a trend question ("how has my rank changed") needs
    several seasons back, not the single row shape_live_rows()'s LLM selection step tends to
    narrow down to.
    For stat_type "stats" with classification["season_named"] falsy (issue #154), an
    additional "career_stats" fetch runs per player and its rows are merged in as SUPPLEMENTAL
    candidates (scope "career", alongside the primary fetch's scope "current_season") -- the
    "stats" endpoint is inherently current-season-scoped, so without this a no-season question
    like "who's better, X or Y" silently got answered from whichever season happens to be
    current, with nothing else to select from. shape_live_rows() decides which scope actually
    answers the question (its prompt prefers "career" unless rank/MMR is needed, since rank
    has no all-time equivalent). A career_stats fetch failure only ever downgrades to a
    warning -- the primary fetch already covers the question.
    For stat_type "operator_stats" the result also carries a "narration_context_note"
    (popped by _attach_narration, so it never reaches the API response) telling the
    narration step to name which win rate and which play count it quotes.
    """
    usernames = classification.get("usernames") or []
    stat_type = classification.get("stat_type") or "stats"
    platform = classification.get("platform")
    platform_assumed = platform is None
    platform = platform or DEFAULT_LIVE_PLATFORM

    if not usernames:
        return {
            "sql": None, "rows": [], "retries": 0, "source": "live", "warning": None,
            "error": "Which player? Please give me your gamertag and platform (PC/PSN/Xbox).",
            "live_meta": {"usernames": [], "platform": platform, "stat_type": stat_type,
                          "cache_hit": False, "stale": False, "fetched_at": None,
                          "platform_assumed": platform_assumed},
        }

    per_user = {u: get_live_stats(u, platform, stat_type) for u in usernames}
    errors = [f"{u}: {r['error']}" for u, r in per_user.items() if r["error"]]
    warnings = [f"{u}: {r['warning']}" for u, r in per_user.items() if r.get("warning")]

    # Issue #154: a "stats" question with no named season also needs the career-scope rollup
    # as a candidate -- fetched SUPPLEMENTAL to, never instead of, the current-season snapshot,
    # since rank/MMR only exists on the current-season side and must stay reachable either way.
    # A career_stats fetch failure is never fatal here: the primary stats fetch already covers
    # the question, so it degrades to a warning and the candidate set just narrows back to
    # today's current-season-only behavior for that player.
    career_per_user = {}
    if stat_type == "stats" and not classification.get("season_named"):
        career_per_user = {u: get_live_stats(u, platform, "career_stats") for u in usernames}
        warnings += [
            f"{u}: career stats unavailable ({r['error']})"
            for u, r in career_per_user.items() if r["error"]
        ]
        warnings += [f"{u}: {r['warning']}" for u, r in career_per_user.items() if r.get("warning")]

    combined_rows = [
        {**row, "player": u}
        for u, r in per_user.items()
        for row in r["rows"]
    ] + [
        {**row, "player": u}
        for u, r in career_per_user.items()
        for row in r["rows"]
    ]

    if not combined_rows:
        error = "; ".join(errors) if errors else "No data returned."
        if platform_assumed:
            error += f" (assumed platform '{platform}' since none was specified — try naming PC/PSN/Xbox explicitly.)"
        return {
            "sql": None, "rows": [], "retries": 0, "source": "live", "error": error, "warning": None,
            "live_meta": {"usernames": usernames, "platform": platform, "stat_type": stat_type,
                          "cache_hit": False, "stale": False, "fetched_at": None,
                          "platform_assumed": platform_assumed},
        }

    if stat_type == "season_history":
        playlist = classification.get("playlist") or DEFAULT_SEASON_PLAYLIST
        filtered = [r for r in combined_rows if r.get("playlist") == playlist]
        if not filtered:
            return {
                "sql": None, "rows": [], "retries": 0, "source": "live",
                "error": f"No {playlist} season data for {', '.join(usernames)}.", "warning": None,
                "live_meta": {
                    "usernames": usernames, "platform": platform, "stat_type": stat_type,
                    "cache_hit": any(r["cache_hit"] for r in per_user.values()),
                    "stale": any(r["stale"] for r in per_user.values()),
                    "fetched_at": next((r["fetched_at"] for r in per_user.values() if r["fetched_at"]), None),
                    "platform_assumed": platform_assumed,
                },
            }
        # Cap per-player, not on the combined list -- otherwise a two-player comparison could
        # silently drop one player's seasons entirely if the other player's rows interleave
        # more recent seasons ahead of them.
        by_player: Dict[str, list] = {}
        for r in filtered:
            by_player.setdefault(r["player"], []).append(r)
        combined_rows = [
            r
            for u in usernames
            for r in sorted(by_player.get(u, []), key=lambda row: row["season"], reverse=True)[
                :SEASON_HISTORY_MAX_SEASONS
            ]
        ]

    if stat_type == "season_history":
        rows = combined_rows
    else:
        rows = shape_live_rows(question, combined_rows)

    # We have rows for at least one player -- any per-user failure (a stale-cache serve, or one
    # player of a comparison not resolving) becomes a warning alongside the data, never a fatal
    # error that would make chatLogic.js/vizspec.js discard the rows we do have (issue #114).
    warning = "; ".join(warnings + errors) if (warnings or errors) else None

    result = {
        "sql": None, "rows": rows, "error": None, "warning": warning, "retries": 0, "source": "live",
        "live_meta": {
            "usernames": usernames, "platform": platform, "stat_type": stat_type,
            "cache_hit": any(r["cache_hit"] for r in per_user.values()),
            "stale": any(r["stale"] for r in per_user.values()),
            "fetched_at": next((r["fetched_at"] for r in per_user.values() if r["fetched_at"]), None),
            "platform_assumed": platform_assumed,
        },
    }
    if stat_type == "operator_stats":
        result["narration_context_note"] = OPERATOR_STATS_NARRATION_NOTE
    return result
