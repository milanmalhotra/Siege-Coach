"""
FastAPI backend for the personal local chat UI (Phase 3.5.3a). Wraps the existing, unchanged
agent.answer() pipeline behind one endpoint. Stateless per-request -- the browser holds the
running conversation and resends it every turn, consistent with how every other function in
this codebase avoids cross-request state. Personal/local use only: CORS is restricted to
localhost origins, no auth, no multi-tenant concerns (see Phase 3.5.3b for that, not yet built).

Run from within this directory: uvicorn server:app --reload --port 8000
"""

from typing import List

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

import agent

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
