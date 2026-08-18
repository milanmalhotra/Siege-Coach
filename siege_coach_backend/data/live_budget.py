"""
Tracks r6data API calls used against the free tier's three rate-limit tiers, and refuses
new calls once close to any of them. Pure DB logic -- has no knowledge of the r6data API
itself, so it can be fully verified without spending any real quota.

Caps confirmed from the API's own X-RateLimit-*-Limit response headers (not assumed):
40/minute, 200/hour, 400/day on the v2 free tier (v1 allowed 400/hour and 2500/day).
"""

import logging
import os
from datetime import datetime, timedelta, timezone
import psycopg2
from dotenv import load_dotenv

from siege_coach_backend.data.connection import get_conn

load_dotenv()

logger = logging.getLogger(__name__)

CAPS = {
    "minute": int(os.getenv("LIVE_API_MINUTE_CAP", "40")),
    "hour": int(os.getenv("LIVE_API_HOUR_CAP", "200")),
    "day": int(os.getenv("LIVE_API_DAY_CAP", "400")),
}

# Fraction of each cap we're willing to use before refusing further calls.
SAFETY_FRACTION = float(os.getenv("LIVE_API_SAFETY_FRACTION", "0.95"))


def _bucket_keys(now=None) -> dict:
    """Returns the current {tier: bucket_key} for minute/hour/day, based on UTC time."""
    now = now or datetime.now(timezone.utc)
    return {
        "minute": f"minute:{now.strftime('%Y-%m-%dT%H:%M')}",
        "hour": f"hour:{now.strftime('%Y-%m-%dT%H')}",
        "day": f"day:{now.strftime('%Y-%m-%d')}",
    }


def get_usage(now=None) -> dict:
    """Returns {tier: calls_used} for the current minute/hour/day buckets."""
    keys = _bucket_keys(now)
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT bucket_key, calls_used FROM live_api_usage WHERE bucket_key = ANY(%s)",
            (list(keys.values()),),
        )
        used_by_key = dict(cur.fetchall())
        return {tier: used_by_key.get(key, 0) for tier, key in keys.items()}
    finally:
        conn.close()


def _weighted_minute_usage(cur, now, current_bucket_used: int) -> float:
    """Approximates a rolling 60s window using the current and previous minute buckets,
    without storing per-call timestamps (issue #127). Calendar-minute buckets alone allow up
    to ~2x the real per-minute cap in a burst spanning a minute boundary (e.g. 38 calls at :59
    + 38 at :01 both look like separate under-cap minutes). Weight the previous bucket by the
    fraction of it still inside the last 60 seconds.
    """
    prev_now = now - timedelta(minutes=1)
    prev_key = f"minute:{prev_now.strftime('%Y-%m-%dT%H:%M')}"
    cur.execute("SELECT calls_used FROM live_api_usage WHERE bucket_key = %s", (prev_key,))
    row = cur.fetchone()
    prev_used = row[0] if row else 0
    seconds_into_minute = now.second + now.microsecond / 1_000_000
    prev_weight = max(0.0, 1 - seconds_into_minute / 60)
    return current_bucket_used + prev_used * prev_weight


def try_reserve_call(n: int = 1, now=None) -> bool:
    """Atomically checks all three tier caps (the minute tier via _weighted_minute_usage's
    rolling-window estimate) and, if the call is allowed, increments all three buckets in the
    same transaction -- combining the check and the increment closes the read-then-write race
    across the FastAPI threadpool that separate can_make_call() + record_calls() calls left
    open (issue #127). Returns False (no buckets touched, transaction rolled back) when any
    tier would exceed its cap.
    """
    now = now or datetime.now(timezone.utc)
    keys = _bucket_keys(now)
    conn = get_conn()
    try:
        cur = conn.cursor()
        # Table-level lock (not a per-row `SELECT ... FOR UPDATE`) serializes every
        # try_reserve_call() transaction against every other one -- given this app's low
        # request volume, a brief full-table lock is a fine trade for not having to reason
        # about per-row lock ordering across three bucket keys. Auto-released at commit/rollback.
        cur.execute("LOCK TABLE live_api_usage IN SHARE ROW EXCLUSIVE MODE")
        for key in keys.values():
            cur.execute(
                "INSERT INTO live_api_usage (bucket_key, calls_used) VALUES (%s, 0) "
                "ON CONFLICT (bucket_key) DO NOTHING",
                (key,),
            )
        cur.execute(
            "SELECT bucket_key, calls_used FROM live_api_usage WHERE bucket_key = ANY(%s)",
            (list(keys.values()),),
        )
        used_by_key = dict(cur.fetchall())

        usage = {
            "minute": _weighted_minute_usage(cur, now, used_by_key.get(keys["minute"], 0)),
            "hour": used_by_key.get(keys["hour"], 0),
            "day": used_by_key.get(keys["day"], 0),
        }
        for tier, cap in CAPS.items():
            effective_cap = int(cap * SAFETY_FRACTION)
            if usage[tier] + n > effective_cap:
                conn.rollback()
                return False

        for key in keys.values():
            cur.execute(
                "UPDATE live_api_usage SET calls_used = calls_used + %s, updated_at = now() "
                "WHERE bucket_key = %s",
                (n, key),
            )
        conn.commit()
        return True
    finally:
        conn.close()


def release_call(n: int = 1, now=None) -> None:
    """Undoes a reservation that turned out not to consume real r6data quota (a network-level
    failure that never reached their gateway, or an auth error) -- decrements the same three
    buckets try_reserve_call() incremented, floored at zero (issue #127). Never raises: this is
    called from inside exception handlers in get_live_stats() (documented "never raises"), so a
    DB error here folds into a logged no-op rather than propagating out."""
    keys = _bucket_keys(now)
    try:
        conn = get_conn()
        try:
            cur = conn.cursor()
            for key in keys.values():
                cur.execute(
                    "UPDATE live_api_usage SET calls_used = GREATEST(calls_used - %s, 0), "
                    "updated_at = now() WHERE bucket_key = %s",
                    (n, key),
                )
            conn.commit()
        finally:
            conn.close()
    except psycopg2.Error:
        logger.exception("release_call: DB error while releasing a reservation -- treating as a no-op")
