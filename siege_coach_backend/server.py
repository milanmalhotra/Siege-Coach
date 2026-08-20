"""
FastAPI backend for the personal local chat UI (Phase 3.5.3a). Wraps the existing, unchanged
dispatch.answer() pipeline behind one endpoint. Stateless per-request -- the browser holds the
running conversation and resends it every turn, consistent with how every other function in
this codebase avoids cross-request state. Personal/local use only: CORS is restricted to
localhost origins, no auth, no multi-tenant concerns (see Phase 3.5.3b for that, not yet built).

Run from the repo root: uvicorn siege_coach_backend.server:app --reload --port 8000
"""

import logging
import os
import threading
from pathlib import Path
from typing import List, Optional

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from siege_coach_backend.dispatch import answer, resolve_followup
from siege_coach_backend.data.replay_positions import get_match_replay
import siege_coach_backend.data.live_stats as live_stats
import siege_coach_backend.data.replay_ingest as replay_ingest
import siege_coach_backend.data.replay_dir_detect as replay_dir_detect
import siege_coach_backend.seed_restore as seed_restore
import siege_coach_backend.app_config as app_config
from siege_coach_backend.clients import proxy_client
import siege_coach_backend.config.logging_config as logging_config

# Runs at import time, and configure_logging() passes force=True -- which unconditionally
# removes and closes any handlers already attached to the root logger. That is deliberate:
# pytest pre-attaches its own handler, which would make a plain basicConfig() a silent no-op.
# Harmless in practice (caplog re-attaches per test), but if intermittent logging-teardown
# errors ever appear in CI, this is the first place to look (issue #42).
logging_config.configure_logging()
logger = logging.getLogger(__name__)

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


class Turn(BaseModel):
    question: str
    answer: str


class AskRequest(BaseModel):
    question: str
    history: List[Turn] = []
    gamertag: Optional[str] = None


@app.post("/api/ask")
def ask(request: AskRequest) -> dict:
    try:
        history = [{"question": t.question, "answer": t.answer} for t in request.history]
        resolved_question = resolve_followup(history, request.question)
        return answer(resolved_question, default_username=request.gamertag)
    except Exception as e:
        logger.exception("/api/ask failed for question=%r", request.question)
        return {"error": str(e)}


GAMERTAG_ERROR = "Gamertag not found on Ubisoft servers"
FOLDER_ERROR = "Folder not found or contains no .rec files"


class SetupRequest(BaseModel):
    gamertag: str
    replay_dir: str
    platform: str = "uplay"


_INGEST_LOCK = threading.Lock()
_INGEST_STATE = {"state": "idle", "matches_done": 0, "matches_total": 0,
                 "rounds_ingested": 0, "phase": "ingesting"}


def _reset_ingest_state_for_tests() -> None:
    with _INGEST_LOCK:
        _INGEST_STATE.update(state="idle", matches_done=0, matches_total=0,
                             rounds_ingested=0, phase="ingesting")


def _run_ingestion(replay_dir: str) -> None:
    def cb(progress: dict) -> None:
        with _INGEST_LOCK:
            _INGEST_STATE.update(progress)

    try:
        replay_ingest.sync_replays_with_progress(replay_dir, cb)  # documented never-raise
    except Exception:
        logger.exception("_run_ingestion failed for replay_dir=%s", replay_dir)
        with _INGEST_LOCK:
            _INGEST_STATE["state"] = "error"
        return
    with _INGEST_LOCK:
        _INGEST_STATE["state"] = "done"


def _start_ingestion(replay_dir: str) -> bool:
    """Starts the single background ingestion thread, or returns False if one is already
    running. Shared by /api/setup and /api/reingest so neither can start a second."""
    with _INGEST_LOCK:
        if _INGEST_STATE["state"] == "running":
            return False
        _INGEST_STATE.update(state="running", matches_done=0, matches_total=0,
                             rounds_ingested=0, phase="ingesting")
    threading.Thread(target=_run_ingestion, args=(replay_dir,), daemon=True).start()
    return True


@app.get("/api/ingest-status")
def ingest_status() -> dict:
    with _INGEST_LOCK:
        return dict(_INGEST_STATE)


class InviteCodeRequest(BaseModel):
    code: str


@app.get("/api/setup-defaults")
def setup_defaults() -> dict:
    """The MatchReplay folder this machine most likely uses (Steam libraries, then Ubisoft
    Connect), or null. The welcome form prefills it; the user can still edit it."""
    try:
        return {"replay_dir": replay_dir_detect.detect_replay_dir()}
    except Exception:
        logger.exception("/api/setup-defaults: detection failed")
        return {"replay_dir": None}


@app.get("/api/app-config")
def get_app_config() -> dict:
    """What the shell needs to decide the first screen: whether this build talks to the
    hosted proxy (desktop) and whether an invite code is already stored."""
    return {"proxy": proxy_client.enabled(),
            "invite_code_set": bool(os.getenv("PROXY_INVITE_CODE")),
            "app_version": proxy_client.APP_VERSION}


@app.post("/api/invite-code")
def set_invite_code(request: InviteCodeRequest) -> dict:
    """Verifies the code against the proxy, then stores it in config.json and the process
    environment. Never raises: {"ok": false, "error": <user-facing message>} on any failure."""
    code = request.code.strip()
    if not code:
        return {"ok": False, "error": "Enter the invite code you were given."}
    if not proxy_client.enabled():
        return {"ok": False, "error": "This build does not use an invite code."}
    try:
        info = proxy_client.whoami(code)
    except proxy_client.ProxyError as e:
        return {"ok": False, "error": str(e)}
    except Exception as e:
        logger.warning("/api/invite-code: proxy unreachable (%s)", e)
        return {"ok": False, "error": "Could not reach the Siege Coach service. Check your connection and try again."}
    app_config.set_invite_code(code)
    return {"ok": True, "label": info.get("label"), "error": None}


@app.get("/api/bootstrap-status")
def bootstrap_status() -> dict:
    """Progress of the desktop build's first-run seed restore (seed_restore.py). 'idle' when
    there is nothing to restore, which is always the case in dev."""
    return seed_restore.status()


@app.get("/api/replay/{match_id}/{round_number}")
def replay(match_id: str, round_number: int) -> dict:
    return get_match_replay(match_id, round_number)  # already never-raises (ADR-0005)


@app.post("/api/setup")
def setup(request: SetupRequest) -> dict:
    """Validates both welcome-screen inputs and reports field-level errors together
    (the UI shows them independently). Never raises -- any unexpected failure is
    reported as that field's validation error. Known simplification: a transient
    r6data outage also renders as "not found" -- acceptable for a personal local
    tool, the user just retries. On success, starts a single background daemon
    thread that runs replay ingestion and reports progress via /api/ingest-status
    -- a second setup call while one is already running does not start another."""
    errors = {"gamertag": None, "replay_dir": None}

    try:
        if not replay_ingest.scan_match_folders(Path(request.replay_dir)):
            errors["replay_dir"] = FOLDER_ERROR
    except Exception as e:
        logger.warning("/api/setup: replay_dir validation failed for replay_dir=%r (%s)",
                       request.replay_dir, e)
        errors["replay_dir"] = FOLDER_ERROR

    try:
        fetch = live_stats.get_live_stats(request.gamertag, request.platform, "stats")
        if fetch["error"] or not fetch["rows"]:
            errors["gamertag"] = GAMERTAG_ERROR
    except Exception as e:
        logger.warning("/api/setup: gamertag validation failed for gamertag=%r (%s)",
                       request.gamertag, e)
        errors["gamertag"] = GAMERTAG_ERROR

    if not any(errors.values()):
        _start_ingestion(request.replay_dir)

    return {"ok": not any(errors.values()), "errors": errors}


class ReingestRequest(BaseModel):
    replay_dir: str


@app.post("/api/reingest")
def reingest(request: ReingestRequest) -> dict:
    """Restarts ingestion for a replay_dir the tester already set up, after a seed restore
    discarded the rows it had produced. Deliberately skips /api/setup's gamertag check: those
    inputs were validated when they were first entered, and re-validating spends a live-API
    call that fails outright offline. A replay_dir that has since gone away is not an error --
    ingestion finds no folders and reports zero, same as any empty run."""
    return {"ok": True, "started": _start_ingestion(request.replay_dir)}


def static_dir() -> Optional[Path]:
    """The built frontend to serve at "/", or None. SIEGE_COACH_STATIC_DIR wins (the desktop
    bundle sets it); otherwise siege_coach_frontend/dist is used when it exists, so a plain
    `npm run build` + uvicorn serves the app from one origin. The Vite dev server on :5173
    is unaffected either way."""
    configured = os.getenv("SIEGE_COACH_STATIC_DIR")
    candidate = Path(configured) if configured else Path(__file__).resolve().parents[1] / "siege_coach_frontend" / "dist"
    return candidate if (candidate / "index.html").is_file() else None


def mount_static(application: FastAPI, directory: Optional[Path]) -> bool:
    """Mounts the SPA build at "/" after every API route so /api/* keeps winning. html=True
    serves index.html for the root; deep links are not needed (the app has one route)."""
    if directory is None:
        return False
    application.mount("/", StaticFiles(directory=str(directory), html=True), name="frontend")
    return True


mount_static(app, static_dir())
