"""
FastAPI backend for the personal local chat UI (Phase 3.5.3a). Wraps the existing, unchanged
agent.answer() pipeline behind one endpoint. Stateless per-request -- the browser holds the
running conversation and resends it every turn, consistent with how every other function in
this codebase avoids cross-request state. Personal/local use only: CORS is restricted to
localhost origins, no auth, no multi-tenant concerns (see Phase 3.5.3b for that, not yet built).

Run from within this directory: uvicorn server:app --reload --port 8000
"""

from pathlib import Path
from typing import List

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

import agent
import live_stats
import replay_ingest

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["POST"],
    allow_headers=["*"],
)


class Turn(BaseModel):
    question: str
    answer: str


class AskRequest(BaseModel):
    question: str
    history: List[Turn] = []


@app.post("/api/ask")
def ask(request: AskRequest) -> dict:
    try:
        history = [{"question": t.question, "answer": t.answer} for t in request.history]
        resolved_question = agent.resolve_followup(history, request.question)
        return agent.answer(resolved_question)
    except Exception as e:
        return {"error": str(e)}


GAMERTAG_ERROR = "Gamertag not found on Ubisoft servers"
FOLDER_ERROR = "Folder not found or contains no .rec files"


class SetupRequest(BaseModel):
    gamertag: str
    replay_dir: str
    platform: str = "uplay"


@app.post("/api/setup")
def setup(request: SetupRequest) -> dict:
    """Validates both welcome-screen inputs and reports field-level errors together
    (the UI shows them independently). Never raises -- any unexpected failure is
    reported as that field's validation error. Known simplification: a transient
    r6data outage also renders as "not found" -- acceptable for a personal local
    tool, the user just retries."""
    errors = {"gamertag": None, "replay_dir": None}

    try:
        if not replay_ingest.scan_match_folders(Path(request.replay_dir)):
            errors["replay_dir"] = FOLDER_ERROR
    except Exception:
        errors["replay_dir"] = FOLDER_ERROR

    try:
        fetch = live_stats.get_live_stats(request.gamertag, request.platform, "stats")
        if fetch["error"] or not fetch["rows"]:
            errors["gamertag"] = GAMERTAG_ERROR
    except Exception:
        errors["gamertag"] = GAMERTAG_ERROR

    return {"ok": not any(errors.values()), "errors": errors}
