"""
Classifies a question as either about the static historical dataset (Season 5 ranked dump +
encyclopedia) or about a specific live player's current stats (r6data API). Reuses ask_model()
like every other LLM call in this codebase -- never a separate Anthropic client.
"""

import json
import re
from model import ask_model

CLASSIFY_SYSTEM_PROMPT = """You classify a question about Rainbow Six Siege as either about
a historical dataset or about a specific live player's current stats.

Respond with ONLY a JSON object, no markdown fences, no explanation:
{"intent": "historical" or "live_player",
 "username": string or null,
 "platform": "uplay" or "psn" or "xbl" or "steam" or null,
 "stat_type": "account_info" or "stats" or "operator_stats" or null}

Rules:
- Set intent to "live_player" ONLY if the question names a specific player and asks about
  their current/live stats, rank, level, or operator performance.
- Otherwise set intent to "historical" (this covers all questions about the aggregate
  Season 5 ranked dataset, operator/weapon/map encyclopedia data, or any question that
  doesn't name a specific live player).
- If intent is "live_player", extract the username exactly as written.
- If platform isn't stated in the question, set it to null (a default will be applied later).
- Choose stat_type based on what's being asked:
  - "stats" for rank, MMR, rank points, wins/losses/kills at the account level
  - "operator_stats" for performance on a specific operator or "most played operator" style questions
  - "account_info" for level, XP, or general profile questions
  - null if intent is "historical\""""


def _extract_json(text: str) -> dict:
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text)
    return json.loads(text.strip())


def classify_intent(question: str) -> dict:
    """
    Returns {"intent": "historical"|"live_player", "username": str|None,
             "platform": str|None, "stat_type": str|None}.
    Falls back to "historical" if the model's response can't be parsed, so a classification
    glitch degrades to the existing, well-tested SQL path rather than crashing.
    """
    raw = ask_model(question, system=CLASSIFY_SYSTEM_PROMPT)
    try:
        result = _extract_json(raw)
    except (json.JSONDecodeError, ValueError):
        return {"intent": "historical", "username": None, "platform": None, "stat_type": None}

    if result.get("intent") not in ("historical", "live_player"):
        result["intent"] = "historical"
    return {
        "intent": result.get("intent"),
        "username": result.get("username"),
        "platform": result.get("platform"),
        "stat_type": result.get("stat_type"),
    }
