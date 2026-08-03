"""
Resolves each match participant's rank at the time their match was played, from r6data's
per-snapshot rank-points history (live_stats.py's "rank_history" stat_type -- this module never
calls r6data_client directly, preserving live_stats.py as the sole gate on real API calls).

enrich_ranks() is the single entry point for both cases: called with no match_ids after every
replay-ingestion session (siege_coach_backend/data/replay_ingest.py), and called with no
match_ids from the standalone scripts/backfill_replay_ranks.py sweep. There is no separate
"live" vs "backfill" code path -- find_unresolved_candidates() naturally covers matches from
this session, matches ingested before this feature existed, and matches where a prior attempt
left a NULL row, all with the same query.
"""

import logging
import os
from datetime import datetime, timezone
from typing import Dict, List, Optional

import siege_coach_backend.data.live_stats as live_stats
from siege_coach_backend.data.connection import get_conn
from siege_coach_backend.data.live_stats import DEFAULT_LIVE_PLATFORM

logger = logging.getLogger(__name__)

# r6data's rank-points history is a rolling window, not a permanent archive -- a match older
# than this can never resolve; that's an expected outcome (see find_unresolved_candidates), not
# something to retry indefinitely. The original design research (2026-08-03) observed ~13-14
# days deep for one test profile and that number shipped as the default; a later live re-check
# found that estimate wrong on two fronts. First, a fresh non-cached fetch against a real
# account (GreasyJam) found data 29.9 days deep. Second, two DIFFERENT accounts (GreasyJam and
# Xquiset, frequent squad-mates but independently checked) both had their oldest entry land on
# the exact same calendar day -- 2026-07-05 -- which rules out both "~14 days" and "since the
# current season started" (Y11S2 began 2026-06-02, 62 days back, and neither account's data
# reached anywhere near that far): if this were an entry-count cap or season-anchored, two
# accounts with different play patterns landing on the identical date would be a wild
# coincidence. A shared, date-based rolling cutoff around 29-30 days is the only hypothesis both
# checks are consistent with. 30 is a small safety margin over the two observed values
# (29.1, 29.9), not a documented API guarantee -- this constant may need revisiting again if a
# future check finds a different number. Overridable for the same reason the other two tunables
# below are.
RANK_HISTORY_WINDOW_DAYS = int(os.getenv("RANK_ENRICHMENT_WINDOW_DAYS", "30"))

# Issue #185: a player who never resolves (wrong platform, private profile, deleted account)
# would otherwise be re-fetched from r6data on every single sweep for the full
# RANK_HISTORY_WINDOW_DAYS their matches stay in the candidate set. Back off for this long after
# a failed fetch.
FAILURE_BACKOFF_HOURS = int(os.getenv("RANK_ENRICHMENT_BACKOFF_HOURS", "24"))

# Issue #186: bounds how many real r6data calls one enrich_ranks() call will make, so a
# background sweep can never block the CLI for long or drain the shared rate-limit budget out
# from under a foreground live query. Players beyond the cap are simply left unresolved this
# sweep -- find_unresolved_candidates() naturally re-offers them next time, whether that's the
# next app launch or a scripts/backfill_replay_ranks.py run.
MAX_CALLS_PER_SWEEP = int(os.getenv("RANK_ENRICHMENT_MAX_CALLS_PER_SWEEP", "10"))


def _parse_timestamp(ts: str) -> datetime:
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


def resolve_rank_at_match(history_rows: List[Dict], played_at: datetime) -> Optional[Dict]:
    """
    Picks the history entry with the earliest timestamp at or after played_at -- the rank value
    r6data recorded closest to (and not before) the match, per the approved design. Returns None
    when every entry predates played_at (the match falls outside the tracked window) rather than
    falling back to the closest earlier snapshot -- a stale "current-looking" value would be
    actively misleading, which is the exact problem this feature exists to fix.
    """
    if played_at.tzinfo is None:
        played_at = played_at.replace(tzinfo=timezone.utc)

    candidates = []
    for row in history_rows:
        if row.get("timestamp") is None or row.get("rank_points") is None:
            continue
        rank_points = row.get("rank_points")
        if not isinstance(rank_points, int) or isinstance(rank_points, bool):
            # A non-numeric (or bool -- JSON true/false is not a valid rank_points) value would
            # otherwise reach _upsert_rank's SQL and abort the whole enrichment transaction.
            continue
        try:
            # Parsing AND the comparison both live in this try: a naive (offset-less) timestamp
            # string parses successfully but then raises TypeError when compared against the
            # tz-aware played_at below -- that failure is just as much "one bad row" as a
            # ValueError from a malformed string or an AttributeError from a non-string value,
            # and must not abort the whole sweep either.
            ts = _parse_timestamp(row["timestamp"])
            is_candidate = ts >= played_at
        except (TypeError, ValueError, AttributeError):
            continue
        if is_candidate:
            candidates.append((ts, row))

    if not candidates:
        return None
    return min(candidates, key=lambda pair: pair[0])[1]


def find_unresolved_candidates(cur, match_ids: Optional[List[str]] = None) -> List[Dict]:
    """
    Every (match, player) pair still missing a resolved rank -- covers three cases with one
    query: a match enrichment has never touched, a match with a prior failed attempt (a NULL
    row already written by _upsert_rank), and backlog from before this feature existed (no row
    at all). Bounded to RANK_HISTORY_WINDOW_DAYS: older matches can never resolve against
    r6data's rolling history, so there's no reason to spend quota looking. Also excludes rows
    with an empty username -- a pre-existing replay-ingestion data-quality gap (some player
    wasn't captured for one match) produces these; r6data rejects an empty nameOnPlatform with a
    guaranteed 400, so without this guard that (match, "") pair would burn one real API call
    every day forever (FAILURE_BACKOFF_HOURS expires, it's re-offered, it fails again). The root
    cause belongs to replay ingestion, not here -- see the filed follow-up issue.
    """
    query = """
        SELECT DISTINCT m.match_id, m.played_at, r.username
        FROM replay_matches m
        JOIN replay_operator_round_stats r ON r.match_id = m.match_id
        LEFT JOIN replay_player_ranks rpr
            ON rpr.match_id = m.match_id AND rpr.username = r.username
            AND rpr.rank_resolved_at IS NOT NULL
        WHERE rpr.match_id IS NULL
          AND m.played_at IS NOT NULL
          AND r.username <> ''
          AND m.played_at > now() - make_interval(days => %s)
    """
    params = [RANK_HISTORY_WINDOW_DAYS]
    if match_ids is not None:
        query += " AND m.match_id = ANY(%s)"
        params.append(match_ids)
    query += " ORDER BY m.match_id, r.username"

    cur.execute(query, params)
    return [
        {"match_id": match_id, "played_at": played_at, "username": username}
        for match_id, played_at, username in cur.fetchall()
    ]


def _recent_failure_usernames(cur, usernames: List[str]) -> set:
    if not usernames:
        return set()
    cur.execute(
        "SELECT username FROM rank_lookup_failures WHERE username = ANY(%s) "
        "AND failed_at > now() - make_interval(hours => %s)",
        (usernames, FAILURE_BACKOFF_HOURS),
    )
    return {row[0] for row in cur.fetchall()}


def _record_failure(cur, username: str) -> None:
    cur.execute(
        "INSERT INTO rank_lookup_failures (username, failed_at) VALUES (%s, now()) "
        "ON CONFLICT (username) DO UPDATE SET failed_at = EXCLUDED.failed_at",
        (username,),
    )


def _clear_failure(cur, username: str) -> None:
    cur.execute("DELETE FROM rank_lookup_failures WHERE username = %s", (username,))


def _upsert_rank(cur, match_id: str, username: str, entry: Optional[Dict],
                  resolved_at: Optional[datetime]) -> None:
    """
    The WHERE clause on the UPDATE branch is what makes a resolved row immutable: once
    rank_resolved_at IS NOT NULL, this upsert becomes a no-op for that row no matter what a
    later pass tries to write. A row written with entry=None (resolution failed) leaves
    rank_resolved_at NULL, so find_unresolved_candidates() picks it up again next sweep.
    """
    cur.execute(
        """
        INSERT INTO replay_player_ranks
            (match_id, username, rank_name_at_match, rank_points_at_match, rank_color_at_match,
             rank_resolved_at)
        VALUES (%s, %s, %s, %s, %s, %s)
        ON CONFLICT (match_id, username) DO UPDATE SET
            rank_name_at_match = EXCLUDED.rank_name_at_match,
            rank_points_at_match = EXCLUDED.rank_points_at_match,
            rank_color_at_match = EXCLUDED.rank_color_at_match,
            rank_resolved_at = EXCLUDED.rank_resolved_at
        WHERE replay_player_ranks.rank_resolved_at IS NULL
        """,
        (
            match_id, username,
            entry.get("rank_name") if entry else None,
            entry.get("rank_points") if entry else None,
            entry.get("rank_color") if entry else None,
            resolved_at,
        ),
    )


def enrich_ranks(match_ids: Optional[List[str]] = None) -> Dict[str, int]:
    """
    Resolves rank-at-match-time for every (match, player) pair find_unresolved_candidates()
    returns. Never raises: a resolution failure for one player must not abort the batch for
    everyone else (spec requirement) -- get_live_stats() already folds every r6data failure mode
    into an empty rows list, so a per-player try/except here would be redundant, not protective.

    Called with no match_ids after every ingestion session (replay_ingest.py) and from the
    standalone backfill script (scripts/backfill_replay_ranks.py) -- both call sites are
    identical; match_ids exists only to let tests scope a run to one fixture match.
    """
    conn = get_conn()
    try:
        cur = conn.cursor()
        candidates = find_unresolved_candidates(cur, match_ids=match_ids)
        if not candidates:
            return {"resolved": 0, "unresolved": 0}

        unique_players = sorted({c["username"] for c in candidates})
        recent_failures = _recent_failure_usernames(cur, unique_players)

        histories = {username: [] for username in unique_players}
        calls_made = 0
        for username in unique_players:
            if username in recent_failures or calls_made >= MAX_CALLS_PER_SWEEP:
                continue
            result = live_stats.get_live_stats(username, DEFAULT_LIVE_PLATFORM, "rank_history")
            if not result["cache_hit"]:
                calls_made += 1
            histories[username] = result["rows"]
            if result["error"] or not result["rows"]:
                _record_failure(cur, username)
            else:
                _clear_failure(cur, username)

        now = datetime.now(timezone.utc)
        resolved = 0
        unresolved = 0
        for c in candidates:
            entry = resolve_rank_at_match(histories[c["username"]], c["played_at"])
            if entry:
                _upsert_rank(cur, c["match_id"], c["username"], entry, now)
                resolved += 1
            else:
                _upsert_rank(cur, c["match_id"], c["username"], None, None)
                unresolved += 1

        conn.commit()
        return {"resolved": resolved, "unresolved": unresolved}
    finally:
        conn.close()
