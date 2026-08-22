"""
Orchestrates a live player-stats lookup: check the cache, check the rate-limit budget,
call the r6data API if needed, update the cache, and normalize the raw JSON into flat
rows consistent with the SQL path's row-of-dicts convention.

This is the only place that decides whether a real API call happens -- live_client.py
just makes the call, live_budget.py just tracks usage, this module wires them together.
"""

import logging
import os
import re
from datetime import datetime, timedelta, timezone
from typing import List, Dict, Optional
import psycopg2
import psycopg2.extras
from dotenv import load_dotenv

import siege_coach_backend.clients.r6data_client as live_client
from siege_coach_backend.clients import proxy_client
import siege_coach_backend.data.live_budget as live_budget
from siege_coach_backend.data.connection import get_conn
import siege_coach_backend.domain.rank_tiers as rank_tiers

load_dotenv()

logger = logging.getLogger(__name__)

TTL_HOURS = int(os.getenv("LIVE_STATS_TTL_HOURS", "24"))

# PC; assumed when a live-player question doesn't state one. Shared by agents/live.py and
# agents/evaluation_flow.py so the two live-data paths can't silently disagree on the default.
DEFAULT_LIVE_PLATFORM = "uplay"

FETCHERS = {
    "account_info": lambda u, p: live_client.fetch_account_info(u, p),
    "stats": lambda u, p: live_client.fetch_stats(u, p, platform_family="pc"),
    "operator_stats": lambda u, p: live_client.fetch_operator_stats(u, p),
    "ban_status": lambda u, p: live_client.fetch_is_banned(u, p),
    "season_history": lambda u, p: live_client.fetch_seasons_stats(u, p),
    "playtime": lambda u, p: live_client.fetch_operator_stats(u, p),
    # Issue #154: same raw payload as season_history (the all-time rollup lives in the same
    # response, in the segments season_history discards), normalized separately below.
    "career_stats": lambda u, p: live_client.fetch_seasons_stats(u, p),
    "rank_history": lambda u, p: live_client.fetch_rank_points_history(u, p),
}

# The all-time rollup's own sessionType spelling differs from every per-season segment's
# ("quickplay" vs "quick-match") -- a real inconsistency in r6data's response, not something
# to propagate. Extend if another mismatch turns up.
_SESSION_TYPE_ALIASES = {"quickplay": "quick-match"}


def _clean(value):
    """Upstream strings arrive padded often enough to matter; anything else passes through."""
    return value.strip() if isinstance(value, str) else value


def _get_cached(username: str, platform: str, stat_type: str) -> Optional[dict]:
    conn = get_conn()
    try:
        cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        cur.execute(
            """
            SELECT raw_json, fetched_at FROM live_stats_cache
            WHERE username = %s AND platform = %s AND stat_type = %s
            """,
            (username.lower(), platform, stat_type),
        )
        row = cur.fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def _upsert_cache(username: str, platform: str, stat_type: str, raw_json: dict) -> None:
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute(
            """
            INSERT INTO live_stats_cache (username, platform, stat_type, raw_json, fetched_at)
            VALUES (%s, %s, %s, %s, now())
            ON CONFLICT (username, platform, stat_type) DO UPDATE
                SET raw_json = EXCLUDED.raw_json, fetched_at = now()
            """,
            (username.lower(), platform, stat_type, psycopg2.extras.Json(raw_json)),
        )
        conn.commit()
    finally:
        conn.close()


def _is_stale(fetched_at) -> bool:
    if fetched_at.tzinfo is None:
        fetched_at = fetched_at.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) - fetched_at > timedelta(hours=TTL_HOURS)


def normalize_live_rows(stat_type: str, raw_json: dict) -> List[Dict]:
    if stat_type == "account_info":
        return [{
            "level": raw_json.get("level"),
            "xp": raw_json.get("xp"),
            "platforms": [p.get("platformType") for p in raw_json.get("profiles", [])],
        }]

    if stat_type == "operator_stats":
        rows = [
            {
                # r6data ships some names padded ("Azami "), which reaches roster labels and
                # the Impact Score's own operator lookup, where a padded key matches nothing.
                "operator": _clean(op.get("operator")),
                "side": _clean(op.get("side")),
                "kd": op.get("kd"),
                # Named for its denominator: the row also carries match_win_percent, the two
                # disagree freely, and a bare "win_percent" reads as either to any consumer.
                "round_win_percent": op.get("winPercent"),
                "headshot_percent": op.get("headshotPercent"),
                "kills": op.get("kills"),
                "deaths": op.get("deaths"),
                "rounds_played": op.get("roundsPlayed"),
                "matches_played": op.get("matchesPlayed"),
                # Added for the Impact Score feature (Phase 3.5.4) -- additive fields, same
                # cache entry as the existing operator_stats rows above.
                "first_bloods": op.get("firstBloods"),
                "first_deaths": op.get("firstDeaths"),
                "clutches": op.get("clutches"),
                "clutches_lost": op.get("clutchesLost"),
                "match_win_percent": op.get("matchWinPercent"),
            }
            for op in raw_json.get("operators", [])
        ]
        # domain/impact_score.py's score_operator() divides by rounds_played and does
        # arithmetic directly on match_win_percent/kd/headshot_percent/clutches* -- a row with
        # zero rounds or a null required field would crash it, and answer_evaluation()'s
        # named-operator path calls score_operator() directly, bypassing score_roster()'s
        # min-rounds filter. Drop unscoreable rows here, once, rather than re-validating at
        # every call site.
        required_fields = ("kd", "match_win_percent", "headshot_percent", "rounds_played",
                           "deaths", "clutches", "clutches_lost", "first_bloods", "first_deaths")
        return [
            r for r in rows
            if r.get("rounds_played") not in (None, 0)
            and all(r.get(f) is not None for f in required_fields)
        ]

    if stat_type == "stats":
        rows = []
        for profile in raw_json.get("platform_families_full_profiles", []):
            for board in profile.get("board_ids_full_profiles", []):
                board_id = board.get("board_id")
                for season in board.get("full_profiles", []):
                    p = season.get("profile", {})
                    next_rank, rp_to_next = rank_tiers.next_division(p.get("rank_points"))
                    rows.append({
                        "board": board_id,
                        "season_id": season.get("season_id"),
                        # r6data's own "rank" is an internal tier ID (22 for Platinum 4). No
                        # surface displays it, and stated in prose it reads like a ladder
                        # position, so the row carries the tier name the card shows instead.
                        "rank": rank_tiers.tier_label(p.get("rank_points")),
                        "next_rank": next_rank,
                        "rp_to_next_rank": rp_to_next,
                        "rank_points": p.get("rank_points"),
                        "max_rank_points": p.get("max_rank_points"),
                        "kills": p.get("kills"),
                        "deaths": p.get("deaths"),
                        "wins": p.get("wins"),
                        "losses": p.get("losses"),
                        # Issue #154: lets shape_live_rows (and its prompt guidance) tell a
                        # current-season snapshot apart from a career_stats rollup row once
                        # both scopes can appear in the same candidate set.
                        "scope": "current_season",
                    })
        return rows

    if stat_type == "ban_status":
        alerts = raw_json.get("banAlerts", [])
        return [{
            "is_banned": raw_json.get("isBanned", False),
            "ban_count": len(alerts),
            "reasons": [a.get("reasonName") for a in alerts],
            "most_recent_ban_date": alerts[0].get("banDate") if alerts else None,
        }]

    if stat_type == "season_history":
        segments = raw_json.get("data", {}).get("segments", [])
        rows = []
        for seg in segments:
            attrs = seg.get("attributes", {})
            season = attrs.get("season")
            if season is None:
                # Some segments are non-season-scoped rollups (e.g. an all-time "ranked"
                # aggregate) with no per-season attribution -- they can never validly answer a
                # "how have my seasons changed" question, so exclude them here rather than
                # relying on the LLM selection step in shape_live_rows to consistently do it.
                continue
            meta = seg.get("metadata", {})
            stats = seg.get("stats", {})
            # Older seasons (pre-rename) use "mmr"/"maxMmr" instead of "rankPoints"/
            # "maxRankPoints" -- prefer the new names, fall back to the old ones so old-season
            # rows aren't silently left with a null rank_points.
            rank_points_field = stats.get("rankPoints") or stats.get("mmr") or {}
            max_rank_points_field = stats.get("maxRankPoints") or stats.get("maxMmr") or {}
            rows.append({
                "season": season,
                "season_name": meta.get("seasonName"),
                # sessionType is the API's playlist label (ranked / quick-match / standard /
                # event / arcade / dual-front) -- without it, same-season segments from
                # different playlists are indistinguishable downstream.
                "playlist": attrs.get("sessionType"),
                "matches_played": stats.get("matchesPlayed", {}).get("value"),
                "matches_won": stats.get("matchesWon", {}).get("value"),
                "matches_lost": stats.get("matchesLost", {}).get("value"),
                "kd_ratio": stats.get("kdRatio", {}).get("value"),
                "rank_points": rank_points_field.get("value"),
                "max_rank_points": max_rank_points_field.get("value"),
            })
        return rows

    if stat_type == "career_stats":
        # Issue #154: the segments season_history's branch above excludes (season is None)
        # ARE the all-time/career rollup a no-season "stats" question needs -- they're just
        # never captured anywhere else. One row per rollup segment: one true grand total
        # (no sessionType at all) plus one per playlist the player has ever used. Reuses
        # "stats"'s field vocabulary (kills/deaths/wins/losses), not season_history's
        # (matches_won/matches_lost), since this is an alternate source for the SAME "stats"
        # stat_type semantic, not a season_history variant -- a required_fields check written
        # against "stats" rows must keep matching once career rows enter the candidate set.
        segments = raw_json.get("data", {}).get("segments", [])
        rows = []
        for seg in segments:
            attrs = seg.get("attributes", {})
            if attrs.get("season") is not None:
                continue
            session_type = attrs.get("sessionType")
            playlist = "overall" if session_type is None else _SESSION_TYPE_ALIASES.get(
                session_type, session_type)
            stats = seg.get("stats", {})
            rows.append({
                "playlist": playlist,
                "kills": stats.get("kills", {}).get("value"),
                "deaths": stats.get("deaths", {}).get("value"),
                "wins": stats.get("matchesWon", {}).get("value"),
                "losses": stats.get("matchesLost", {}).get("value"),
                "kd_ratio": stats.get("kdRatio", {}).get("value"),
                "matches_played": stats.get("matchesPlayed", {}).get("value"),
                "scope": "career",
            })
        return rows

    if stat_type == "rank_history":
        entries = raw_json.get("data", {}).get("history", {}).get("data", [])
        rows = []
        for entry in entries:
            if not isinstance(entry, list) or len(entry) != 2:
                continue
            timestamp, payload = entry
            metadata = payload.get("metadata", {}) if isinstance(payload, dict) else {}
            rows.append({
                "timestamp": timestamp,
                "rank_points": payload.get("value") if isinstance(payload, dict) else None,
                "rank_name": metadata.get("rank"),
                "rank_color": metadata.get("color"),
            })
        return rows

    if stat_type == "playtime":
        ops = raw_json.get("operators", [])
        total_ms = sum(op.get("timePlayedMs", 0) or 0 for op in ops)
        return [{
            "total_hours_played": round(total_ms / 1000 / 3600, 1),
            "operator_count": len(ops),
        }]

    raise ValueError(f"Unknown stat_type: {stat_type}")


def _season_chronological_lookup(cur) -> Dict[int, str]:
    """Maps r6data's numeric season_id to a human season name (e.g. 41 -> "Silent Hunt").
    r6data's season_id is the 0-indexed chronological rank of the season among every real
    Siege season ever released (Y0S0=0, Y1S1=1, ...) -- verified against 22 real season_ids
    from eval/live_fixtures/greasyjam_uplay_season_history.json against the local `seasons`
    table, all exact matches (issue #153). Two seasons (Y8S2/Y8S3) have a NULL start_date, so
    ordering must use `code` (e.g. "Y8S2"), not start_date, to land them in the right slot.
    """
    cur.execute("SELECT name, code FROM seasons")

    def sort_key(row):
        match = re.match(r"Y(\d+)S(\d+)", row[1] or "")
        return (int(match.group(1)), int(match.group(2))) if match else (9999, 9999)

    ordered = sorted(cur.fetchall(), key=sort_key)
    return {i: name for i, (name, _code) in enumerate(ordered)}


def resolve_season_name(season_id: Optional[int]) -> Optional[str]:
    """Resolves a "stats" row's numeric season_id to a human season name via the local
    seasons table (issue #153) -- the raw r6data "stats" payload only ever includes the
    numeric id, unlike season_history's response which carries a name directly. Never
    raises: any DB error folds into None, matching this module's other DB helpers."""
    if season_id is None:
        return None
    try:
        conn = get_conn()
        try:
            cur = conn.cursor()
            return _season_chronological_lookup(cur).get(season_id)
        finally:
            conn.close()
    except psycopg2.Error:
        logger.exception("resolve_season_name failed for season_id=%s", season_id)
        return None


def _normalize_and_enrich(stat_type: str, raw_json: dict) -> List[Dict]:
    rows = normalize_live_rows(stat_type, raw_json)
    if stat_type == "stats":
        for row in rows:
            row["season_name"] = resolve_season_name(row.get("season_id"))
    return rows


def get_live_stats(username: str, platform: str, stat_type: str) -> dict:
    """
    Returns {"rows": [...], "cache_hit": bool, "stale": bool, "fetched_at": str|None,
             "error": str|None, "warning": str|None}.
    "error" is set only when no usable rows exist at all. "warning" is set when rows ARE
    returned despite a recoverable issue (serving a stale cache because the rate-limit budget
    is exhausted, or because a live r6data call failed) -- "error" stays None in that case so
    callers never discard real data just because something else also happened (issue #114).
    Never raises -- every failure mode folds into "error" or "warning".
    """
    if stat_type not in FETCHERS:
        return {"rows": [], "cache_hit": False, "stale": False, "fetched_at": None,
                "error": f"Unknown stat_type: {stat_type}", "warning": None}

    try:
        cached = _get_cached(username, platform, stat_type)
    except psycopg2.Error:
        logger.exception("get_live_stats: cache read failed for username=%s platform=%s "
                          "stat_type=%s -- treating as cache miss", username, platform, stat_type)
        cached = None

    if cached and not _is_stale(cached["fetched_at"]):
        return {
            "rows": _normalize_and_enrich(stat_type, cached["raw_json"]),
            "cache_hit": True, "stale": False,
            "fetched_at": cached["fetched_at"].isoformat(), "error": None, "warning": None,
        }

    reserved_at = datetime.now(timezone.utc)
    if not live_budget.try_reserve_call(now=reserved_at):
        if cached:
            return {
                "rows": _normalize_and_enrich(stat_type, cached["raw_json"]),
                "cache_hit": True, "stale": True,
                "fetched_at": cached["fetched_at"].isoformat(), "error": None,
                "warning": "Rate-limit budget exhausted; showing last cached result.",
            }
        return {"rows": [], "cache_hit": False, "stale": False, "fetched_at": None,
                "error": "Rate-limit budget exhausted and no cached data for this player.",
                "warning": None}

    try:
        raw_json = FETCHERS[stat_type](username, platform)
    except live_client.PlayerNotFoundError as e:
        logger.warning("get_live_stats: player not found username=%s platform=%s",
                       username, platform)
        # try_reserve_call() already recorded this call -- confirmed: even not-found
        # responses consume quota, so the reservation stays.
        return {"rows": [], "cache_hit": False, "stale": False, "fetched_at": None,
                "error": str(e), "warning": None}
    except live_client.R6DataAPIError as e:
        logger.exception("get_live_stats: r6data API error for username=%s platform=%s "
                         "stat_type=%s", username, platform, stat_type)
        if e.status_code == 0:
            live_budget.release_call(now=reserved_at)  # never reached their gateway, didn't actually consume quota
        if cached:
            return {
                "rows": _normalize_and_enrich(stat_type, cached["raw_json"]),
                "cache_hit": True, "stale": True,
                "fetched_at": cached["fetched_at"].isoformat(), "error": None,
                "warning": f"r6data API error, showing last cached result: {e}",
            }
        return {"rows": [], "cache_hit": False, "stale": False, "fetched_at": None,
                "error": str(e), "warning": None}
    except live_client.R6DataAuthError as e:
        logger.exception("get_live_stats: r6data auth error for username=%s platform=%s",
                         username, platform)
        live_budget.release_call(now=reserved_at)  # an invalid key never actually reaches/consumes quota
        return {"rows": [], "cache_hit": False, "stale": False, "fetched_at": None,
                "error": str(e), "warning": None}
    except proxy_client.ProxyError as e:
        # Desktop builds route through the hosted proxy; its rejections (quota, invite,
        # upgrade) carry user-facing messages and must honor the same never-raise contract
        # (ADR-0005). The call never reached r6data, so the reservation is released.
        logger.warning("get_live_stats: proxy rejected the call for username=%s platform=%s "
                       "stat_type=%s (%s)", username, platform, stat_type, e)
        live_budget.release_call(now=reserved_at)
        if cached:
            return {
                "rows": _normalize_and_enrich(stat_type, cached["raw_json"]),
                "cache_hit": True, "stale": True,
                "fetched_at": cached["fetched_at"].isoformat(), "error": None,
                "warning": f"{e} Showing the last cached result.",
            }
        return {"rows": [], "cache_hit": False, "stale": False, "fetched_at": None,
                "error": str(e), "warning": None}

    # try_reserve_call() already recorded this call -- no further budget bookkeeping needed.
    try:
        _upsert_cache(username, platform, stat_type, raw_json)
    except psycopg2.Error:
        logger.exception("get_live_stats: cache write failed for username=%s platform=%s "
                          "stat_type=%s -- returning fresh data uncached", username, platform, stat_type)
    return {
        "rows": _normalize_and_enrich(stat_type, raw_json),
        "cache_hit": False, "stale": False,
        "fetched_at": datetime.now(timezone.utc).isoformat(), "error": None, "warning": None,
    }
