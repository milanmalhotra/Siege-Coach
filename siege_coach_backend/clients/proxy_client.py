"""
HTTP transport to the hosted Siege Coach proxy, which holds the Anthropic, Voyage and r6data
keys behind per-tester invite codes. Active only when PROXY_URL is set; the three vendor
clients (anthropic_client, schema_context's query embed, r6data_client) each branch here
instead of calling the vendor directly. Dev and eval leave PROXY_URL unset and are unaffected.

Proxy-level rejections carry a user-facing message as str(e). A hard rejection (unknown or
revoked code, app too old, daily cap until it resets) is remembered so answer() can refuse
up front instead of spending three failing calls on every question.
"""

import logging
import os
import threading
from datetime import datetime, timezone
from typing import Optional

import requests
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

APP_VERSION = os.getenv("SIEGE_COACH_APP_VERSION", "0.0.0-dev")
TIMEOUT_SECS = float(os.getenv("PROXY_TIMEOUT_SECS", "90"))


class ProxyError(Exception):
    """Base for proxy-level failures. str(e) is safe to show to the user."""


class ProxyInviteError(ProxyError):
    pass


class ProxyQuotaError(ProxyError):
    def __init__(self, message: str, resets_at: Optional[datetime]):
        self.resets_at = resets_at
        super().__init__(message)


class ProxyUpgradeError(ProxyError):
    pass


_block_lock = threading.Lock()
_block: dict = {"error": None}


def enabled() -> bool:
    return bool(os.getenv("PROXY_URL"))


def _base_url() -> str:
    return os.getenv("PROXY_URL", "").rstrip("/")


def _headers(code: Optional[str] = None) -> dict:
    return {
        "X-Invite-Code": code if code is not None else os.getenv("PROXY_INVITE_CODE", ""),
        "X-App-Version": APP_VERSION,
    }


def blocked_reason() -> Optional[str]:
    """The user-facing message of a remembered hard rejection, or None. A quota block
    clears itself once its reset time has passed."""
    with _block_lock:
        err = _block["error"]
        if isinstance(err, ProxyQuotaError) and err.resets_at is not None \
                and datetime.now(timezone.utc) >= err.resets_at:
            _block["error"] = None
            return None
        return str(err) if err else None


def clear_block() -> None:
    with _block_lock:
        _block["error"] = None


def _remember(err: ProxyError) -> None:
    with _block_lock:
        _block["error"] = err


def _parse_resets_at(value) -> Optional[datetime]:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _raise_for_status(r: requests.Response) -> None:
    if r.status_code < 400:
        return
    try:
        detail = r.json().get("error", {}) if r.headers.get("content-type", "").startswith("application/json") else {}
    except ValueError:
        detail = {}
    message = detail.get("message") if isinstance(detail, dict) else None

    if r.status_code == 401:
        err = ProxyInviteError(message or "Your invite code was not recognized. Check it in "
                                          "Settings, or ask for a new one.")
        _remember(err)
        raise err
    if r.status_code == 429:
        resets_at = _parse_resets_at(detail.get("resets_at") if isinstance(detail, dict) else None)
        when = f" It resets at {resets_at.strftime('%H:%M UTC')}." if resets_at else ""
        err = ProxyQuotaError(message or f"You've reached today's usage limit.{when}", resets_at)
        _remember(err)
        raise err
    if r.status_code == 426:
        err = ProxyUpgradeError(message or "This version of Siege Coach is too old to keep "
                                           "using. Please update to the latest release.")
        _remember(err)
        raise err
    raise ProxyError(message or f"The Siege Coach service returned an error (status {r.status_code}).")


def post(path: str, payload: dict) -> dict:
    """POST JSON to the proxy and return the decoded JSON body. Raises a ProxyError
    subclass on rejection, requests.RequestException on transport failure."""
    r = requests.post(_base_url() + path, json=payload, headers=_headers(), timeout=TIMEOUT_SECS)
    _raise_for_status(r)
    return r.json()


def whoami(code: str) -> dict:
    """Verifies an invite code without spending anything. Raises the same ProxyError
    subclasses as any other call; a success clears a remembered block, since the user has
    just supplied a working code."""
    r = requests.get(_base_url() + "/v1/whoami", headers=_headers(code), timeout=TIMEOUT_SECS)
    _raise_for_status(r)
    clear_block()
    return r.json()


def get(path: str, params: dict) -> dict:
    r = requests.get(_base_url() + path, params=params, headers=_headers(), timeout=TIMEOUT_SECS)
    _raise_for_status(r)
    return r.json()
