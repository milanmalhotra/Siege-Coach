"""
Tracks r6data API calls used against the free tier's three rate-limit tiers, and refuses
new calls once close to any of them. Pure DB logic -- has no knowledge of the r6data API
itself, so it can be fully verified without spending any real quota.

Caps confirmed from the API's own X-RateLimit-*-Limit response headers (not assumed):
40/minute, 400/hour, 2500/day.
"""

import os
from datetime import datetime, timezone
import psycopg2
from dotenv import load_dotenv

load_dotenv()

CAPS = {
    "minute": int(os.getenv("LIVE_API_MINUTE_CAP", "40")),
    "hour": int(os.getenv("LIVE_API_HOUR_CAP", "400")),
    "day": int(os.getenv("LIVE_API_DAY_CAP", "2500")),
}

# Fraction of each cap we're willing to use before refusing further calls.
SAFETY_FRACTION = float(os.getenv("LIVE_API_SAFETY_FRACTION", "0.95"))


def get_conn():
    url = os.getenv("DATABASE_URL", "postgresql://localhost/siege_coach")
    return psycopg2.connect(url)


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


def can_make_call(n: int = 1, now=None) -> bool:
    usage = get_usage(now)
    for tier, cap in CAPS.items():
        effective_cap = int(cap * SAFETY_FRACTION)
        if usage[tier] + n > effective_cap:
            return False
    return True


def record_calls(n: int = 1, now=None) -> dict:
    """Atomically increments all three tier buckets. Returns the new {tier: calls_used}."""
    keys = _bucket_keys(now)
    conn = get_conn()
    try:
        cur = conn.cursor()
        result = {}
        for tier, key in keys.items():
            cur.execute(
                """
                INSERT INTO live_api_usage (bucket_key, calls_used, updated_at)
                VALUES (%s, %s, now())
                ON CONFLICT (bucket_key) DO UPDATE
                    SET calls_used = live_api_usage.calls_used + EXCLUDED.calls_used,
                        updated_at = now()
                RETURNING calls_used
                """,
                (key, n),
            )
            result[tier] = cur.fetchone()[0]
        conn.commit()
        return result
    finally:
        conn.close()
