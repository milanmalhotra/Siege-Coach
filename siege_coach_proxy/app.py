"""
Siege Coach proxy: the one hosted component of the desktop distribution. Holds the Anthropic,
Voyage and r6data keys and forwards the three call shapes the backend's proxy_client sends,
gated by per-tester invite codes with daily caps.

Run: uvicorn siege_coach_proxy.app:app --port 8080
Env: ANTHROPIC_API_KEY, VOYAGE_API_KEY, R6DATA_API_KEY, PROXY_DB_PATH (default proxy.sqlite),
     PROXY_MIN_APP_VERSION (optional, e.g. 1.2.0), PROXY_ALLOWED_MODELS (comma list).
"""

import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Any, List, Optional

import anthropic
import requests
import voyageai
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from siege_coach_proxy.store import Store, next_utc_midnight

logger = logging.getLogger(__name__)

R6DATA_BASE_URL = os.getenv("R6DATA_BASE_URL", "https://public-api.arenyze.com")
R6DATA_ALLOWED_PATHS = {"/r6/api/v2/profile", "/r6/api/v2/operators"}
ALLOWED_MODELS = {m.strip() for m in os.getenv("PROXY_ALLOWED_MODELS", "claude-sonnet-4-6").split(",") if m.strip()}
MAX_TOKENS_CAP = int(os.getenv("PROXY_MAX_TOKENS_CAP", "4096"))
MIN_APP_VERSION = os.getenv("PROXY_MIN_APP_VERSION", "")

app = FastAPI(title="Siege Coach proxy")

_store: Optional[Store] = None
_anthropic: Optional[anthropic.Anthropic] = None
_voyage: Optional[voyageai.Client] = None


def get_store() -> Store:
    global _store
    if _store is None:
        _store = Store(os.getenv("PROXY_DB_PATH", "proxy.sqlite"))
    return _store


def _get_anthropic() -> anthropic.Anthropic:
    global _anthropic
    if _anthropic is None:
        _anthropic = anthropic.Anthropic(api_key=os.getenv("ANTHROPIC_API_KEY"), max_retries=4, timeout=60)
    return _anthropic


def _get_voyage() -> voyageai.Client:
    global _voyage
    if _voyage is None:
        _voyage = voyageai.Client(api_key=os.getenv("VOYAGE_API_KEY"))
    return _voyage


def _error(status: int, code: str, message: str, **extra) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message, **extra})


@app.exception_handler(HTTPException)
async def _http_exception_handler(request: Request, exc: HTTPException):
    detail = exc.detail if isinstance(exc.detail, dict) else {"code": "error", "message": str(exc.detail)}
    return JSONResponse(status_code=exc.status_code, content={"error": detail})


def _version_tuple(v: str) -> Optional[tuple]:
    core = v.split("-", 1)[0]
    try:
        return tuple(int(p) for p in core.split("."))
    except ValueError:
        return None


def _check_version(app_version: str) -> None:
    if not MIN_APP_VERSION or app_version.endswith("-dev"):
        return
    got, need = _version_tuple(app_version), _version_tuple(MIN_APP_VERSION)
    if got is None or need is None or got < need:
        raise _error(426, "upgrade_required",
                     "This version of Siege Coach is too old to keep using. Please update to the latest release.",
                     min_version=MIN_APP_VERSION)


def require_code(x_invite_code: str = Header(default=""),
                 x_app_version: str = Header(default="0.0.0-dev")) -> dict:
    _check_version(x_app_version)
    entry = get_store().get_code(x_invite_code.strip()) if x_invite_code else None
    if entry is None or entry["revoked"]:
        raise _error(401, "invalid_invite_code",
                     "Your invite code was not recognized. Check it in Settings, or ask for a new one.")
    return entry


def _quota_error(what: str) -> HTTPException:
    resets_at = next_utc_midnight()
    return _error(429, "quota_exceeded",
                  f"You've reached today's {what} limit. It resets at {resets_at.strftime('%H:%M UTC')}.",
                  resets_at=resets_at.isoformat())


class AskModelRequest(BaseModel):
    model: str
    messages: List[dict]
    max_tokens: int = 2048
    temperature: float = 0.0
    system: Optional[Any] = None


def _prompt_chars(req: AskModelRequest) -> int:
    total = sum(len(str(m.get("content", ""))) for m in req.messages)
    if req.system is not None:
        total += len(str(req.system))
    return total


class EmbedRequest(BaseModel):
    texts: List[str]
    input_type: str = "query"


@app.get("/v1/health")
def health() -> dict:
    return {"ok": True, "min_app_version": MIN_APP_VERSION or None}


@app.get("/v1/whoami")
def whoami(entry: dict = Depends(require_code)) -> dict:
    """Lets the app validate an invite code at first run without spending anything."""
    used = get_store().usage_today(entry["code"])
    return {"label": entry["label"], "daily_token_cap": entry["daily_token_cap"],
            "daily_r6data_cap": entry["daily_r6data_cap"], "used_today": used}


@app.post("/v1/ask-model")
def ask_model(req: AskModelRequest, entry: dict = Depends(require_code)) -> dict:
    store = get_store()
    if store.usage_today(entry["code"])["tokens"] >= entry["daily_token_cap"]:
        raise _quota_error("usage")
    if req.model not in ALLOWED_MODELS:
        raise _error(400, "model_not_allowed", f"Model {req.model!r} is not allowed.")
    if _prompt_chars(req) > 200_000:
        raise _error(413, "prompt_too_large", "Prompt too large.")

    kwargs = {"model": req.model, "messages": req.messages,
              "max_tokens": min(req.max_tokens, MAX_TOKENS_CAP), "temperature": req.temperature}
    if req.system is not None:
        kwargs["system"] = req.system
    try:
        response = _get_anthropic().messages.create(**kwargs)
    except Exception:
        logger.exception("anthropic call failed for code %s", entry["label"])
        raise _error(502, "upstream_error", "The language model is unavailable right now. Try again shortly.")

    usage = getattr(response, "usage", None)
    usage_dict = {name: (getattr(usage, name, 0) or 0) for name in
                  ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")}
    # All four, not just the uncached pair: the classifier's system prompt is cached, so on a
    # hit ~2,900 of its ~2,920 input tokens arrive as cache_read and counting only input_tokens
    # meters roughly 20. Cache reads are cheap, not free, and a cap that ignores them does not
    # bound what it claims to.
    store.add_usage(entry["code"], tokens=sum(usage_dict.values()), llm_calls=1)
    return {"text": response.content[0].text, "usage": usage_dict}


@app.post("/v1/embed")
def embed(req: EmbedRequest, entry: dict = Depends(require_code)) -> dict:
    store = get_store()
    if store.usage_today(entry["code"])["tokens"] >= entry["daily_token_cap"]:
        raise _quota_error("usage")
    if len(req.texts) > 16 or sum(len(t) for t in req.texts) > 20_000:
        raise _error(413, "embed_too_large", "Too much text to embed.")
    try:
        result = _get_voyage().embed(req.texts, model="voyage-3", input_type=req.input_type)
    except Exception:
        logger.exception("voyage embed failed for code %s", entry["label"])
        raise _error(502, "upstream_error", "The embedding service is unavailable right now. Try again shortly.")
    # Embedding tokens count against the same daily_token_cap this endpoint checks on the way
    # in. Without this the check is against a total the endpoint never contributes to.
    store.add_usage(entry["code"], tokens=getattr(result, "total_tokens", 0) or 0)
    return {"embeddings": [list(map(float, e)) for e in result.embeddings]}


@app.get("/v1/r6data")
def r6data(request: Request, entry: dict = Depends(require_code)) -> dict:
    """Forwards the query string to the r6data v2 path named by the `path` param (whitelisted)
    and relays r6data's own status and body, so the backend's status handling stays shared
    between direct and proxied transports."""
    store = get_store()
    # Every rejectable condition is checked before the shared budget is reserved: a reserve
    # on a request that is then refused would let one code holder drain the shared budget
    # for free (reproduced in review as a denial of service on all other testers).
    params = dict(request.query_params)
    path = params.pop("path", "")
    if path not in R6DATA_ALLOWED_PATHS:
        raise _error(400, "path_not_allowed", f"r6data path {path!r} is not allowed.")
    if store.usage_today(entry["code"])["r6data_calls"] >= entry["daily_r6data_cap"]:
        raise _quota_error("player-lookup")
    if not store.try_reserve_r6data():
        raise _error(429, "shared_r6data_budget",
                     "Player lookups are temporarily rate-limited across all users. Try again in a minute.",
                     resets_at=(datetime.now(timezone.utc).replace(second=0, microsecond=0)
                                + timedelta(minutes=1)).isoformat())
    try:
        r = requests.get(R6DATA_BASE_URL + path, headers={"api-key": os.getenv("R6DATA_API_KEY", "")},
                         params=params, timeout=15)
    except requests.RequestException as e:
        raise _error(502, "upstream_error", f"r6data unreachable: {e}")
    store.add_usage(entry["code"], r6data_calls=1)
    return {"status": r.status_code, "body": r.text}
