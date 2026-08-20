"""
SQLite store for the proxy: invite codes, per-code daily usage, and the shared r6data
rate-limit buckets. One file on a persistent volume; the proxy is the only writer.
"""

import os
import secrets
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from typing import Optional

DEFAULT_TOKEN_CAP = int(os.getenv("PROXY_DEFAULT_TOKEN_CAP", "200000"))
DEFAULT_R6DATA_CAP = int(os.getenv("PROXY_DEFAULT_R6DATA_CAP", "100"))

# The r6data v2 free tier, confirmed from its own X-RateLimit-*-Limit headers (v3.64).
# tests/proxy/test_proxy_app.py pins these equal to live_budget.CAPS so the two deployables
# cannot drift apart again.
R6DATA_CAPS = {
    "minute": int(os.getenv("LIVE_API_MINUTE_CAP", "40")),
    "hour": int(os.getenv("LIVE_API_HOUR_CAP", "200")),
    "day": int(os.getenv("LIVE_API_DAY_CAP", "400")),
}
R6DATA_SAFETY_FRACTION = float(os.getenv("LIVE_API_SAFETY_FRACTION", "0.95"))

_SCHEMA = """
CREATE TABLE IF NOT EXISTS invite_codes (
    code             TEXT PRIMARY KEY,
    label            TEXT NOT NULL,
    daily_token_cap  INTEGER NOT NULL,
    daily_r6data_cap INTEGER NOT NULL,
    revoked          INTEGER NOT NULL DEFAULT 0,
    created_at       TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS usage (
    code         TEXT NOT NULL,
    day          TEXT NOT NULL,
    tokens       INTEGER NOT NULL DEFAULT 0,
    llm_calls    INTEGER NOT NULL DEFAULT 0,
    r6data_calls INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (code, day)
);
CREATE TABLE IF NOT EXISTS r6data_buckets (
    bucket_key TEXT PRIMARY KEY,
    used       INTEGER NOT NULL DEFAULT 0
);
"""


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _day(now: datetime) -> str:
    return now.strftime("%Y-%m-%d")


def next_utc_midnight(now: Optional[datetime] = None) -> datetime:
    now = now or _utc_now()
    return (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)


def new_code_value() -> str:
    raw = secrets.token_hex(6)
    return f"{raw[0:4]}-{raw[4:8]}-{raw[8:12]}"


class Store:
    def __init__(self, path: str):
        self.path = path
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(_SCHEMA)

    # ---- invite codes ----

    def create_code(self, label: str, daily_token_cap: int = DEFAULT_TOKEN_CAP,
                    daily_r6data_cap: int = DEFAULT_R6DATA_CAP) -> str:
        code = new_code_value()
        with self._lock:
            self._conn.execute(
                "INSERT INTO invite_codes VALUES (?, ?, ?, ?, 0, ?)",
                (code, label, daily_token_cap, daily_r6data_cap, _utc_now().isoformat()),
            )
        return code

    def revoke_code(self, code: str) -> bool:
        with self._lock:
            cur = self._conn.execute("UPDATE invite_codes SET revoked = 1 WHERE code = ?", (code,))
        return cur.rowcount > 0

    def get_code(self, code: str) -> Optional[dict]:
        row = self._conn.execute(
            "SELECT code, label, daily_token_cap, daily_r6data_cap, revoked, created_at "
            "FROM invite_codes WHERE code = ?", (code,)).fetchone()
        if row is None:
            return None
        keys = ("code", "label", "daily_token_cap", "daily_r6data_cap", "revoked", "created_at")
        return dict(zip(keys, row))

    def list_codes(self) -> list:
        rows = self._conn.execute(
            "SELECT code, label, daily_token_cap, daily_r6data_cap, revoked, created_at "
            "FROM invite_codes ORDER BY created_at").fetchall()
        keys = ("code", "label", "daily_token_cap", "daily_r6data_cap", "revoked", "created_at")
        return [dict(zip(keys, r)) for r in rows]

    # ---- per-code usage ----

    def usage_today(self, code: str, now: Optional[datetime] = None) -> dict:
        now = now or _utc_now()
        row = self._conn.execute(
            "SELECT tokens, llm_calls, r6data_calls FROM usage WHERE code = ? AND day = ?",
            (code, _day(now))).fetchone()
        tokens, llm_calls, r6data_calls = row if row else (0, 0, 0)
        return {"tokens": tokens, "llm_calls": llm_calls, "r6data_calls": r6data_calls}

    def add_usage(self, code: str, tokens: int = 0, llm_calls: int = 0, r6data_calls: int = 0,
                  now: Optional[datetime] = None) -> None:
        now = now or _utc_now()
        with self._lock:
            self._conn.execute(
                "INSERT INTO usage (code, day, tokens, llm_calls, r6data_calls) VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(code, day) DO UPDATE SET tokens = tokens + excluded.tokens, "
                "llm_calls = llm_calls + excluded.llm_calls, "
                "r6data_calls = r6data_calls + excluded.r6data_calls",
                (code, _day(now), tokens, llm_calls, r6data_calls),
            )

    def usage_report(self, days: int = 7) -> list:
        since = _day(_utc_now() - timedelta(days=days))
        rows = self._conn.execute(
            "SELECT u.day, u.code, c.label, u.tokens, u.llm_calls, u.r6data_calls "
            "FROM usage u JOIN invite_codes c ON c.code = u.code "
            "WHERE u.day >= ? ORDER BY u.day DESC, c.label", (since,)).fetchall()
        keys = ("day", "code", "label", "tokens", "llm_calls", "r6data_calls")
        return [dict(zip(keys, r)) for r in rows]

    # ---- shared r6data budget ----

    def try_reserve_r6data(self, now: Optional[datetime] = None) -> bool:
        """Reserve one r6data call against the shared minute/hour/day caps. Refuses once
        any tier is at its safety fraction. Buckets are keyed by UTC wall-clock windows."""
        now = now or _utc_now()
        keys = {
            "minute": f"minute:{now.strftime('%Y-%m-%dT%H:%M')}",
            "hour": f"hour:{now.strftime('%Y-%m-%dT%H')}",
            "day": f"day:{now.strftime('%Y-%m-%d')}",
        }
        with self._lock:
            for tier, key in keys.items():
                row = self._conn.execute(
                    "SELECT used FROM r6data_buckets WHERE bucket_key = ?", (key,)).fetchone()
                used = row[0] if row else 0
                if used + 1 > int(R6DATA_CAPS[tier] * R6DATA_SAFETY_FRACTION):
                    return False
            for key in keys.values():
                self._conn.execute(
                    "INSERT INTO r6data_buckets (bucket_key, used) VALUES (?, 1) "
                    "ON CONFLICT(bucket_key) DO UPDATE SET used = used + 1", (key,))
            # Old buckets are dead weight; drop anything not from today.
            self._conn.execute(
                "DELETE FROM r6data_buckets WHERE bucket_key LIKE 'day:%' AND bucket_key != ? "
                "OR bucket_key LIKE 'hour:%' AND bucket_key NOT LIKE ? "
                "OR bucket_key LIKE 'minute:%' AND bucket_key NOT LIKE ?",
                (keys["day"], f"hour:{now.strftime('%Y-%m-%d')}%",
                 f"minute:{now.strftime('%Y-%m-%dT%H')}%"))
        return True
