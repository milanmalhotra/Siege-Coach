"""
Raw HTTP transport to the r6data live stats API. This is the only place in the codebase
that makes real network calls to r6data -- mirrors model.py's role as the single door to
the Anthropic API. Has no knowledge of caching or budget tracking; every call made here is
a real, quota-consuming request (confirmed: even error responses decrement the API's own
rate-limit counters, so callers must account for failed attempts too, not just successes).
"""

import logging
import os
import json
import requests
from pathlib import Path
from typing import List
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

BASE_URL = "https://api.r6data.com/api/stats"
REPLAY_UPLOAD_URL = "https://r6data.com/api/replays/api/upload"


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
    """
    r6data signals 'player not found' as an HTTP 500 whose JSON body embeds a
    string-encoded nested error containing 'CollectorResultStatus::NotFound' /
    'could not find the player' -- not a clean 404. Verified against a real call.
    """
    lowered = body_text.lower()
    return "notfound" in lowered.replace("::", "").replace("_", "") or "could not find the player" in lowered


def _request(params: dict) -> dict:
    headers = {"api-key": _get_api_key()}
    try:
        r = requests.get(BASE_URL, headers=headers, params=params, timeout=15)
    except requests.RequestException as e:
        logger.exception("_request failed for params=%r", params)
        raise R6DataAPIError(0, str(e))

    if r.status_code == 401 or r.status_code == 403:
        raise R6DataAuthError(f"r6data auth failed (status {r.status_code}): {r.text[:300]}")

    if r.status_code >= 400:
        if _is_not_found_body(r.text):
            raise PlayerNotFoundError(
                params.get("nameOnPlatform", "?"), params.get("platformType", "?")
            )
        raise R6DataAPIError(r.status_code, r.text)

    return r.json()


def fetch_account_info(username: str, platform: str) -> dict:
    return _request({"type": "accountInfo", "nameOnPlatform": username, "platformType": platform})


def fetch_stats(username: str, platform: str, platform_family: str = "pc") -> dict:
    return _request({
        "type": "stats",
        "nameOnPlatform": username,
        "platformType": platform,
        "platform_families": platform_family,
    })


def fetch_operator_stats(username: str, platform: str) -> dict:
    return _request({"type": "operatorStats", "nameOnPlatform": username, "platformType": platform})


def fetch_seasons_stats(username: str, platform: str) -> dict:
    return _request({"type": "seasonsStats", "nameOnPlatform": username, "platformType": platform})


def fetch_is_banned(username: str, platform: str) -> dict:
    return _request({"type": "isBanned", "nameOnPlatform": username, "platformType": platform})


def upload_replay(file_paths: List[Path]) -> dict:
    """
    Uploads one match's round replay (.rec) files together in a single request -- r6data
    requires every file in one upload to belong to the same match. Returns the parsed
    response: {"matchID": str, "match": {...}, "rounds": [...], "quota": {...}}.
    Never call this with files from more than one match's folder.
    """
    headers = {"api-key": _get_api_key()}
    opened = []
    try:
        for p in file_paths:
            opened.append(open(p, "rb"))
        files = [("replayFiles", (p.name, fh, "application/octet-stream")) for p, fh in zip(file_paths, opened)]
        try:
            r = requests.post(REPLAY_UPLOAD_URL, headers=headers, files=files, timeout=60)
        except requests.RequestException as e:
            logger.exception("upload_replay failed for %d file(s)", len(file_paths))
            raise R6DataAPIError(0, str(e))
    finally:
        for fh in opened:
            fh.close()

    if r.status_code == 401 or r.status_code == 403:
        raise R6DataAuthError(f"r6data auth failed (status {r.status_code}): {r.text[:300]}")
    if r.status_code >= 400:
        raise R6DataAPIError(r.status_code, r.text)

    return r.json()
