"""
Classifies a question as one of three intents: about the static historical dataset (Season 5
ranked dump + encyclopedia), about a specific live player's current stats (r6data API,
including first-person "my"/"I" questions about the asker's own account), or out of scope
entirely (not about Rainbow Six Siege data at all). Reuses ask_model() like every other LLM
call in this codebase -- never a separate Anthropic client.
"""

import json
import re
from model import ask_model

CLASSIFY_SYSTEM_PROMPT = """You classify a question about Rainbow Six Siege as one of three
intents: "historical" (the aggregate Season 5 ranked dataset or encyclopedia data),
"live_player" (a specific live player's current stats, rank, bans, or history -- including
first-person questions like "my" or "I" that refer to the asker's own account), or
"out_of_scope" (anything not about Rainbow Six Siege data at all).

Respond with ONLY a JSON object, no markdown fences, no explanation:
{"intent": "historical" or "live_player" or "out_of_scope",
 "usernames": [string, ...] or [],
 "platform": "uplay" or "psn" or "xbl" or "steam" or null,
 "stat_type": "account_info" or "stats" or "operator_stats" or "ban_status" or "season_history" or "playtime" or null}

Rules:
- Set intent to "live_player" if the question asks about a specific player's current/live
  stats, rank, level, bans, playtime, or performance history -- whether the player is named
  explicitly (e.g. "GreasyJam") or referred to in first person ("my stats", "am I improving",
  "what's my K/D").
- If the question names two players and asks to compare them (e.g. "who's better, X or Y"),
  set "usernames" to both, in the order mentioned.
- If the question is first-person ("my", "I", "me") and does not also name a specific player,
  set "usernames" to [] -- the caller will ask the user to identify themselves.
- Set intent to "out_of_scope" if the question isn't about Rainbow Six Siege at all (e.g.
  general trivia, other games, unrelated topics).
- Otherwise set intent to "historical" (this covers all questions about the aggregate Season 5
  ranked dataset, operator/weapon/map encyclopedia data, or any question that doesn't name or
  refer to a specific live player).
- If platform isn't stated in the question, set it to null (a default will be applied later).
- Choose stat_type based on what's being asked:
  - "stats" for rank, MMR, rank points, wins/losses/kills at the account level
  - "operator_stats" for performance on a specific operator, "most played operator", "best
    operator", or "biggest weakness" style questions
  - "account_info" for level, XP, or general profile questions
  - "ban_status" for whether a player has been banned, reported, or is suspected of cheating
  - "season_history" for questions about improvement, trends, or stats over time/across seasons
  - "playtime" for questions about how much or how long a player has played overall
  - null if intent is "historical" or "out_of_scope\""""


def _extract_json(text: str) -> dict:
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text)
    return json.loads(text.strip())


def classify_intent(question: str) -> dict:
    """
    Returns {"intent": "historical"|"live_player"|"out_of_scope", "usernames": [str, ...],
             "platform": str|None, "stat_type": str|None}.
    Falls back to "historical" if the model's response can't be parsed, so a classification
    glitch degrades to the existing, well-tested SQL path rather than crashing.
    """
    raw = ask_model(question, system=CLASSIFY_SYSTEM_PROMPT)
    try:
        result = _extract_json(raw)
    except (json.JSONDecodeError, ValueError):
        return {"intent": "historical", "usernames": [], "platform": None, "stat_type": None}

    if result.get("intent") not in ("historical", "live_player", "out_of_scope"):
        result["intent"] = "historical"

    usernames = result.get("usernames")
    if not isinstance(usernames, list):
        usernames = []

    return {
        "intent": result.get("intent"),
        "usernames": usernames,
        "platform": result.get("platform"),
        "stat_type": result.get("stat_type"),
    }
