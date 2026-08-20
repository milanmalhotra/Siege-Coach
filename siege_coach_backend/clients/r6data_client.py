"""
Raw HTTP transport to the r6data live stats API (v2, served from public-api.arenyze.com
since the v1 api.r6data.com endpoint was removed with HTTP 410 in August 2026). This is
the only place in the codebase that makes real network calls to r6data -- mirrors
anthropic_client's role as the single door to the Anthropic API. Has no knowledge of
caching or budget tracking; every call made here is a real, quota-consuming request
(confirmed: even error responses decrement the API's own rate-limit counters, so callers
must account for failed attempts too, not just successes).

v2 folds five of the old per-type calls into one /profile response whose sub-objects
(stats, account, banned, seasons, history) are shape-identical to the v1 bodies, so each
fetch function returns just its sub-object and everything downstream is unchanged.
"""

import json
import logging
import os
import time
from typing import Optional
import requests
from dotenv import load_dotenv

from siege_coach_backend.clients import proxy_client

load_dotenv()

logger = logging.getLogger(__name__)

BASE_URL = os.getenv("R6DATA_BASE_URL", "https://public-api.arenyze.com")
PROFILE_PATH = "/r6/api/v2/profile"
THROTTLE_RETRY_MAX_WAIT_SECS = float(os.getenv("R6DATA_THROTTLE_RETRY_MAX_WAIT_SECS", "5"))
OPERATORS_PATH = "/r6/api/v2/operators"


class PlayerNotFoundError(Exception):
    def __init__(self, username: str, platform: str):
        self.username = username
        self.platform = platform
        super().__init__(f"Player '{username}' not found on platform '{platform}'")


class R6DataAuthError(Exception):
    pass


class R6DataAPIError(Exception):
    def __init__(self, status_code: int, body: str):
        self.status_code = status_code
        self.body = body
        super().__init__(f"r6data API error (status {status_code}): {body[:300]}")


def _get_api_key() -> str:
    key = os.getenv("R6DATA_API_KEY")
    if not key:
        raise R6DataAuthError("R6DATA_API_KEY not set in environment")
    return key


def _is_not_found_body(body_text: str) -> bool:
    """v2 answers a clean 404 with code PLAYER_NOT_FOUND. v1 buried it in a 500 whose body
    embedded 'CollectorResultStatus::NotFound' / 'could not find the player'; still matched
    so a cached v1-era body or a regression upstream degrades the same way."""
    lowered = body_text.lower()
    return "notfound" in lowered.replace("::", "").replace("_", "") or "could not find the player" in lowered


def _throttle_retry_after(status_code: int, text: str) -> Optional[float]:
    """v2 answers upstream congestion with 503 STATS_UPSTREAM_THROTTLED and a retryAfter in
    seconds. Returns that wait, or None when the response is anything else."""
    if status_code != 503:
        return None
    try:
        body = json.loads(text)
    except ValueError:
        return None
    if not isinstance(body, dict) or body.get("code") != "STATS_UPSTREAM_THROTTLED":
        return None
    try:
        return float(body.get("retryAfter", 0))
    except (TypeError, ValueError):
        return None


def _transport(path: str, params: dict) -> tuple:
    """One GET, direct or via the proxy. Returns (status_code, body_text, parse_json). The
    proxy relays r6data's own status and body, so both routes feed the same handling."""
    if proxy_client.enabled():
        try:
            relay = proxy_client.get("/v1/r6data", {"path": path, **params})
        except proxy_client.ProxyError:
            raise
        except requests.RequestException as e:
            logger.exception("_request via proxy failed for path=%s params=%r", path, params)
            raise R6DataAPIError(0, str(e))
        body = relay["body"]
        return int(relay["status"]), body, lambda: json.loads(body)

    headers = {"api-key": _get_api_key()}
    try:
        r = requests.get(BASE_URL + path, headers=headers, params=params, timeout=15)
    except requests.RequestException as e:
        logger.exception("_request failed for path=%s params=%r", path, params)
        raise R6DataAPIError(0, str(e))
    return r.status_code, r.text, r.json


def _request(path: str, params: dict) -> dict:
    for attempt in range(2):
        status_code, text, parse_json = _transport(path, params)
        wait = _throttle_retry_after(status_code, text)
        if wait is None or attempt == 1:
            break
        # One retry only, capped so a chat request never hangs on upstream congestion. The
        # retry is a second real call against quota, which is why it is not a loop.
        time.sleep(min(wait, THROTTLE_RETRY_MAX_WAIT_SECS))
    return _handle_response(status_code, text, params, parse_json)


def _handle_response(status_code: int, text: str, params: dict, parse_json) -> dict:
    if status_code == 401 or status_code == 403:
        raise R6DataAuthError(f"r6data auth failed (status {status_code}): {text[:300]}")

    if status_code >= 400:
        if status_code == 404 or _is_not_found_body(text):
            raise PlayerNotFoundError(
                params.get("nameOnPlatform", "?"), params.get("platformType", "?")
            )
        raise R6DataAPIError(status_code, text)

    try:
        return parse_json()
    except ValueError as e:
        raise R6DataAPIError(status_code, f"non-JSON response body: {e}")


def _fetch_profile(username: str, platform: str, platform_family: str = "pc") -> dict:
    return _request(PROFILE_PATH, {
        "nameOnPlatform": username,
        "platformType": platform,
        "platform_families": platform_family,
    })


def _sub_object(payload: dict, key: str, username: str, platform: str) -> dict:
    value = payload.get(key)
    if not isinstance(value, dict):
        raise R6DataAPIError(200, f"profile response has no {key!r} object for {username}@{platform}")
    return value


def fetch_account_info(username: str, platform: str) -> dict:
    return _sub_object(_fetch_profile(username, platform), "account", username, platform)


def fetch_stats(username: str, platform: str, platform_family: str = "pc") -> dict:
    return _sub_object(_fetch_profile(username, platform, platform_family), "stats", username, platform)


def fetch_operator_stats(username: str, platform: str) -> dict:
    payload = _request(OPERATORS_PATH, {"nameOnPlatform": username, "platformType": platform})
    return _sub_object(payload, "operators", username, platform)


def fetch_seasons_stats(username: str, platform: str) -> dict:
    return _sub_object(_fetch_profile(username, platform), "seasons", username, platform)


def fetch_rank_points_history(username: str, platform: str) -> dict:
    """
    Per-snapshot rank-points ledger (v1's type=seasonalStats, now the profile's `history`
    sub-object -- distinct from fetch_seasons_stats's `seasons`, a per-season aggregate).
    Response shape: data.history.data is an array of [isoTimestamp, {value, metadata: {rank,
    color}, ...}] tuples. Window depth is not a documented guarantee -- observed ~13-14 days
    for one test profile initially, later re-checked at ~30 days for a different, less
    active account (siege_coach_backend/data/rank_enrichment.py's RANK_HISTORY_WINDOW_DAYS
    default reflects the corrected observation).
    """
    return _sub_object(_fetch_profile(username, platform), "history", username, platform)


def fetch_is_banned(username: str, platform: str) -> dict:
    return _sub_object(_fetch_profile(username, platform), "banned", username, platform)
