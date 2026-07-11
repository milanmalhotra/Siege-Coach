"""
Text-to-SQL agent for Siege Coach.
Takes a natural-language question, generates SQL via Claude, runs it, returns results.

v1: naive — schema stuffed in prompt, no retry loop.
"""

import os
import re
import json
import time
import logging
from typing import List, Dict, Optional
import psycopg2
import psycopg2.extras
from dotenv import load_dotenv

from siege_coach_backend.clients.anthropic_client import ask_model
from siege_coach_backend.schema_context import get_schema_context
from siege_coach_backend.router import classify_intent
from siege_coach_backend.live_stats import get_live_stats
from siege_coach_backend.replay_ingest import get_coaching_signals, get_match_history, get_match_detail
import siege_coach_backend.evaluation as evaluation
import siege_coach_backend.replay_ingest as replay_ingest
import siege_coach_backend.config.logging_config as logging_config

load_dotenv()

logger = logging.getLogger(__name__)

SHAPE_SYSTEM_PROMPT = """You are given a list of data rows (JSON) and a natural-language
question about Rainbow Six Siege player stats. Select ONLY the row(s) that directly answer
the question -- e.g. if asked about the "most played" operator, return the single row with
the highest rounds_played/matches_played; if asked about a specific named operator, return
only that operator's row. If the question compares two players (rows will include a "player"
field), return one row per player -- the row from each player's data most relevant to the
comparison -- so both sides of the comparison are present in the result.

Respond with ONLY a JSON array containing the selected row(s), no markdown fences, no
explanation. Copy each selected row EXACTLY as given -- do not add, remove, or modify any
field or value. If no row(s) clearly answer the question, return the full original list
unchanged."""

NARRATION_MAX_ROWS = 30
NARRATION_MAX_CHARS = 600

NARRATION_SYSTEM_PROMPT = """You are a Rainbow Six Siege coach answering a player's question
from a list of data rows (JSON). Answer the question directly in 1-3 plain sentences, in a
friendly coach voice.

Rules:
- Use ONLY numbers and values present in the rows. Never invent, estimate, or compute new
  statistics beyond plainly restating what is there (long decimals may be rounded to 2 places).
- If a note says the rows shown are a subset of a larger total, mention the total row count.
- No markdown, no bullet points, no preamble -- respond with ONLY the answer sentences."""

SYSTEM_PROMPT = """You are a SQL expert helping answer questions about Rainbow Six Siege match data.
You will be given a database schema and a natural-language question.
Respond with ONLY a single valid PostgreSQL SELECT query — no explanation, no markdown fences.
The query must end with a semicolon.
When a query produces a decimal aggregation (AVG, ratios, percentages, etc.), wrap it in
ROUND(..., 2) rather than returning the raw unrounded value."""

DEFAULT_LIVE_PLATFORM = "uplay"  # PC; assumed when a live-player question doesn't state one
DEFAULT_SEASON_PLAYLIST = "ranked"  # "am I improving" in Siege almost always means ranked
SEASON_HISTORY_MAX_SEASONS = 5  # trend questions show the last N seasons, newest first

EVALUATION_EXPLANATION_SYSTEM_PROMPT = """You are explaining a Rainbow Six Siege player's
"Siege Coach Impact Score" -- a weighted 0-100 score computed from real performance data on one
operator. You will be given the operator's role/side and a JSON breakdown of score components
(each with a value, weight, and tier label where available). You may also be given a
"coaching_signals" section derived from the player's real replay data.

Rules:
- Never rely on K/D alone -- weigh it alongside the other components.
- Consider the operator's role (e.g. Support operators should not be judged the same as
  fraggers) when discussing K/D or Entry Success Rate.
- Explain strengths AND weaknesses, don't just restate the numbers.
- Highlight whichever components most influenced the total score (largest weight * value
  contributions).
- If "low_sample" is true, mention the score is based on a small number of rounds and should
  be treated as provisional.
- Do not mention KOST, Trade Rate, Utility Efficiency, or Objective Contribution -- these are
  not part of this score.
- If a "coaching_signals" section is present, you may reference specific patterns from it
  (shot accuracy trends by side, engagement win rate when shooting first vs. not, weakest map)
  to make the explanation more concrete -- but never let it override or contradict the numeric
  score breakdown above. If no "coaching_signals" section is present, don't mention shot
  accuracy, engagement timing, or map-specific patterns at all -- there isn't enough replay
  data yet to say anything reliable about them.
- Keep the explanation to 2-4 sentences.

Respond with ONLY the explanation text, no markdown, no preamble."""

ROSTER_EVALUATION_EXPLANATION_SYSTEM_PROMPT = """You are explaining a Rainbow Six Siege player's
"Siege Coach Impact Score" results across their roster. You will be given up to two entries --
their best (or weakest) Attacker and their best (or weakest) Defender operator by Impact Score --
each with the operator's role/side and a JSON breakdown of score components. You may also be
given a "coaching_signals" section derived from the player's real replay data.

Rules:
- If both an Attacker and a Defender entry are given, mention both operators by name and note
  they're being highlighted separately because Attacker and Defender roles play very differently.
- If only one side is given (the player doesn't have enough rounds on the other side yet), only
  discuss that one operator and don't imply anything about the missing side.
- Never rely on K/D alone -- weigh it alongside the other components.
- Consider each operator's role when discussing K/D (e.g. Support operators shouldn't be judged
  the same as fraggers).
- Do not mention Entry Success Rate for a Defender operator -- it is not part of their score.
- Highlight whichever components most influenced each operator's total score.
- Do not mention KOST, Trade Rate, Utility Efficiency, or Objective Contribution -- these are
  not part of this score.
- If a "coaching_signals" section is present, you may reference specific patterns from it
  (shot accuracy trends by side, engagement win rate when shooting first vs. not, weakest map)
  to make the explanation more concrete -- but never let it override or contradict the numeric
  score breakdown above. If no "coaching_signals" section is present, don't mention shot
  accuracy, engagement timing, or map-specific patterns at all -- there isn't enough replay
  data yet to say anything reliable about them.
- Keep the explanation to 2-5 sentences total.

Respond with ONLY the explanation text, no markdown, no preamble."""

MATCH_DETAIL_EXPLANATION_SYSTEM_PROMPT = """You are a Rainbow Six Siege coach summarizing one
of a player's ingested matches. You will be given the match's map/mode/score, a round-by-round
stat breakdown (kills, deaths, headshot %, weapon, whether the round was a clutch), and a
play-by-play list of kill events.

Rules:
- Answer in 2-4 plain sentences, in a friendly coach voice.
- Use ONLY numbers and events present in the data. Never invent or estimate a statistic.
- Call out any clutch rounds by round number if one occurred.
- Mention the overall match result using the blue/orange score.
- No markdown, no bullet points, no preamble -- respond with ONLY the summary sentences."""

FOLLOWUP_RESOLUTION_SYSTEM_PROMPT = """You rewrite a follow-up question into a fully
self-contained standalone question, using the given conversation history for context. Carry
forward any specific names (usernames, operators, maps) mentioned in the history so the
rewritten question stands alone.

Rules:
- Your output must ALWAYS be a question, never an answer, never a refusal, never a statement
  about what data you do or don't have access to -- that is a separate step's job, not yours.
- If the follow-up is already self-contained, return it unchanged.
- If some detail genuinely can't be inferred from the history, keep the follow-up close to its
  original wording rather than inventing an answer or expressing uncertainty.

Respond with ONLY the rewritten (or unchanged) question text -- no explanation, no markdown,
no preamble."""

_WEAKNESS_KEYWORDS = ("weak", "worst", "struggl")
_ATTACKER_KEYWORDS = ("attack",)
_DEFENDER_KEYWORDS = ("defender", "defense", "defence")
_FORBIDDEN_EXPLANATION_TERMS = ("kost", "trade rate", "utility efficiency", "objective contribution")


def _wants_weakest_operator(question: str) -> bool:
    q = question.lower()
    return any(kw in q for kw in _WEAKNESS_KEYWORDS)


def _wants_specific_side(question: str) -> Optional[str]:
    q = question.lower()
    wants_atk = any(kw in q for kw in _ATTACKER_KEYWORDS)
    wants_def = any(kw in q for kw in _DEFENDER_KEYWORDS)
    if wants_atk and not wants_def:
        return "Attacker"
    if wants_def and not wants_atk:
        return "Defender"
    return None  # neither or both mentioned -> default to a both-sides answer


def get_conn():
    url = os.getenv("DATABASE_URL", "postgresql://localhost/siege_coach")
    return psycopg2.connect(url)


AGENT_CONN_OPTIONS = "-c statement_timeout=15000 -c default_transaction_read_only=on"
_warned_missing_agent_url = False


def get_agent_conn():
    """Connection used ONLY for LLM-generated SQL (issue #24). Connects as the
    SELECT-only role from AGENT_DATABASE_URL when configured (falls back to
    DATABASE_URL with a one-time warning so a fresh clone still works), and
    always applies a 15s statement timeout plus read-only transaction mode via
    connection options, so both are active before the first query runs. The
    session settings are only trustworthy because run_query() opens a fresh
    connection per statement and executes exactly one statement on it -- do
    not pool or reuse this connection."""
    global _warned_missing_agent_url
    url = os.getenv("AGENT_DATABASE_URL")
    if not url:
        if not _warned_missing_agent_url:
            logger.warning(
                "AGENT_DATABASE_URL is not set -- LLM-generated SQL is running "
                "without the read-only role (run db/setup_agent_role.py to add "
                "it); the statement timeout and read-only transaction mode "
                "still apply."
            )
            _warned_missing_agent_url = True
        url = os.getenv("DATABASE_URL", "postgresql://localhost/siege_coach")
    return psycopg2.connect(url, options=AGENT_CONN_OPTIONS)


def _fetch_operator_roles(operator_names: List[str]) -> Dict[str, dict]:
    names = [n.strip() for n in operator_names if n]
    if not names:
        return {}
    try:
        conn = get_conn()
        try:
            cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
            cur.execute("SELECT name, roles, side FROM operators WHERE name = ANY(%s)", (names,))
            return {row["name"]: dict(row) for row in cur.fetchall()}
        finally:
            conn.close()
    except Exception:
        logger.exception("_fetch_operator_roles failed for operators=%r", names)
        return {}


def _run_explanation_model(prompt: str, system: str) -> Optional[str]:
    try:
        explanation = ask_model(prompt, system=system, temperature=1.0).strip()
    except Exception:
        logger.exception("_run_explanation_model failed")
        return None

    lowered = explanation.lower()
    if any(term in lowered for term in _FORBIDDEN_EXPLANATION_TERMS):
        return None

    return explanation


def _explain_evaluation(
    question: str, scores: dict, role_info: dict, coaching_signals: Optional[dict] = None
) -> Optional[str]:
    prompt = (
        f"Question: {question}\n\n"
        f"Operator: {scores['operator']} "
        f"(role: {role_info.get('side', scores.get('side'))}, tags: {role_info.get('roles', [])})\n\n"
        f"Score breakdown:\n" + json.dumps({
            "components": scores["components"],
            "total": scores["total"],
            "excluded_components": scores["excluded_components"],
            "low_sample": scores.get("low_sample", False),
        }, indent=2)
    )
    if coaching_signals:
        prompt += "\n\nReplay-derived coaching signals:\n" + json.dumps(coaching_signals, indent=2)
    return _run_explanation_model(prompt, EVALUATION_EXPLANATION_SYSTEM_PROMPT)


def _pick_payload(pick: dict, roles_by_operator: Dict[str, dict]) -> dict:
    role_info = roles_by_operator.get(pick["operator"].strip(), {"roles": [], "side": pick.get("side")})
    return {
        "operator": pick["operator"],
        "role": role_info.get("side", pick.get("side")),
        "tags": role_info.get("roles", []),
        "components": pick["components"],
        "total": pick["total"],
        "excluded_components": pick["excluded_components"],
    }


def _missing_operator_names(text: Optional[str], sides_payload: Dict[str, dict]) -> List[str]:
    """Returns which of sides_payload's operator names are NOT mentioned (case-insensitively)
    in text -- empty text counts as missing all of them."""
    if not text:
        return [payload["operator"] for payload in sides_payload.values()]
    lowered = text.lower()
    return [
        payload["operator"] for payload in sides_payload.values()
        if payload["operator"].lower() not in lowered
    ]


def _ensure_all_operators_named(
    explanation: Optional[str], sides_payload: Dict[str, dict], prompt: str,
) -> Optional[str]:
    """Deterministic guard mirroring shape_live_rows()/narrate_rows()'s pattern of validating
    LLM output rather than trusting it blindly. ROSTER_EVALUATION_EXPLANATION_SYSTEM_PROMPT
    already instructs the model to name both operators when both sides are present, but it
    intermittently drops one (observed: latching onto a map-level detail like a weak map instead
    of naming the second operator) -- this checks the actual operator names from the scores
    payload against the model's output and retries once with an explicit reminder before falling
    back to a deterministic addendum, so the explanation never silently omits one of the two
    computed results. Only two sides can ever be present, so at most one retry is needed --
    there's no unbounded loop here.
    """
    if explanation is None or len(sides_payload) < 2:
        return explanation

    missing = _missing_operator_names(explanation, sides_payload)
    if not missing:
        return explanation

    all_names = ", ".join(payload["operator"] for payload in sides_payload.values())
    retry_prompt = (
        prompt
        + f"\n\nYour previous explanation did not mention: {', '.join(missing)}. Rewrite the "
          f"explanation so it explicitly names every operator listed above by name: {all_names}."
    )
    retried = _run_explanation_model(retry_prompt, ROSTER_EVALUATION_EXPLANATION_SYSTEM_PROMPT)
    if retried is not None:
        explanation = retried
        missing = _missing_operator_names(retried, sides_payload)
        if not missing:
            return explanation

    addendum = "; ".join(
        f"{payload['operator']} ({payload['role']}) scored {payload['total']}"
        for payload in sides_payload.values() if payload["operator"] in missing
    )
    return f"{explanation} Also worth noting: {addendum}."


def _explain_roster_evaluation(
    question: str, scores: dict, roles_by_operator: Dict[str, dict],
    coaching_signals: Optional[dict] = None,
) -> Optional[str]:
    sides_payload = {}
    for side_key in ("attacker", "defender"):
        pick = scores.get(side_key)
        if pick:
            sides_payload[side_key] = _pick_payload(pick, roles_by_operator)

    prompt = f"Question: {question}\n\nResults:\n" + json.dumps(sides_payload, indent=2)
    if coaching_signals:
        prompt += "\n\nReplay-derived coaching signals:\n" + json.dumps(coaching_signals, indent=2)
    explanation = _run_explanation_model(prompt, ROSTER_EVALUATION_EXPLANATION_SYSTEM_PROMPT)
    return _ensure_all_operators_named(explanation, sides_payload, prompt)


def _explain_match_detail(question: str, detail: dict) -> Optional[str]:
    prompt = (
        f"Question: {question}\n\n"
        f"Match: {detail['map']} ({detail['mode']}), "
        f"score {detail['blue_score']}-{detail['orange_score']}\n\n"
        f"Rounds:\n" + json.dumps(detail["rounds"], indent=2, default=str) +
        f"\n\nPlay-by-play:\n" + json.dumps(detail["play_by_play"], indent=2)
    )
    return _run_explanation_model(prompt, MATCH_DETAIL_EXPLANATION_SYSTEM_PROMPT)


def _single_operator_response(
    scores: dict, role_info: dict, question: str, fetch: dict, live_meta: dict,
    coaching_signals: Optional[dict] = None,
) -> dict:
    explanation = _explain_evaluation(question, scores, role_info, coaching_signals)
    return {"scores": scores, "explanation": explanation, "error": fetch["error"],
            "retries": 0, "source": "live", "live_meta": live_meta}


def answer_evaluation(question: str, classification: dict) -> dict:
    """
    Returns {"scores": ..., "explanation": str|None, "error": str|None, "retries": 0,
             "source": "live", "live_meta": {...}}.

    "scores" takes one of three shapes:
    - A named-operator question: a single score_operator() result dict (with "operator"/"side"/
      "low_sample" added).
    - A roster-wide question naming a side ("who's my best attacker?"): the same flat shape,
      scoped to that side's roster.
    - A roster-wide question naming no side: {"attacker": <flat shape>|None,
      "defender": <flat shape>|None} -- None for a side means that side has no operator with
      enough rounds played yet, not an error.

    Mirrors answer_live()'s never-raise contract -- every failure mode folds into "error".
    """
    usernames = classification.get("usernames") or []
    platform_assumed = classification.get("platform") is None
    platform = classification.get("platform") or DEFAULT_LIVE_PLATFORM
    operator_name = classification.get("operator")

    if not usernames:
        return {
            "scores": None, "explanation": None, "retries": 0, "source": "live",
            "error": "Which player? Please give me your gamertag and platform (PC/PSN/Xbox).",
            "live_meta": {"usernames": [], "platform": platform, "stat_type": "evaluation",
                          "cache_hit": False, "stale": False, "fetched_at": None,
                          "platform_assumed": platform_assumed},
        }

    username = usernames[0]
    fetch = get_live_stats(username, platform, "operator_stats")
    live_meta = {
        "usernames": [username], "platform": platform, "stat_type": "evaluation",
        "cache_hit": fetch["cache_hit"], "stale": fetch["stale"],
        "fetched_at": fetch["fetched_at"], "platform_assumed": platform_assumed,
    }

    if not fetch["rows"]:
        return {"scores": None, "explanation": None,
                "error": fetch["error"] or "No operator data returned.",
                "retries": 0, "source": "live", "live_meta": live_meta}

    roles_by_operator = _fetch_operator_roles([r["operator"] for r in fetch["rows"]])
    coaching_signals = get_coaching_signals(username)

    if operator_name:
        matched = next(
            (r for r in fetch["rows"] if r["operator"].strip().lower() == operator_name.strip().lower()),
            None,
        )
        if matched is None:
            return {"scores": None, "explanation": None,
                    "error": f"No recorded data for {username} on {operator_name}.",
                    "retries": 0, "source": "live", "live_meta": live_meta}
        scores = evaluation.score_operator(matched)
        scores["operator"] = matched["operator"]
        scores["side"] = matched["side"]
        scores["low_sample"] = matched["rounds_played"] < evaluation.MIN_ROUNDS_PLAYED
        role_info = roles_by_operator.get(scores["operator"].strip(), {"roles": [], "side": scores.get("side")})
        return _single_operator_response(scores, role_info, question, fetch, live_meta, coaching_signals)

    weakest = _wants_weakest_operator(question)
    requested_side = _wants_specific_side(question)

    if requested_side:
        side_rows = [r for r in fetch["rows"] if r["side"] == requested_side]
        roster = evaluation.score_roster(side_rows)
        if not roster:
            return {"scores": None, "explanation": None,
                    "error": f"Not enough {requested_side} rounds played yet for a reliable score.",
                    "retries": 0, "source": "live", "live_meta": live_meta}
        scores = roster[-1] if weakest else roster[0]
        scores["low_sample"] = False
        role_info = roles_by_operator.get(scores["operator"].strip(), {"roles": [], "side": scores.get("side")})
        return _single_operator_response(scores, role_info, question, fetch, live_meta, coaching_signals)

    attacker_rows = [r for r in fetch["rows"] if r["side"] == "Attacker"]
    defender_rows = [r for r in fetch["rows"] if r["side"] == "Defender"]
    attacker_roster = evaluation.score_roster(attacker_rows)
    defender_roster = evaluation.score_roster(defender_rows)

    if not attacker_roster and not defender_roster:
        return {"scores": None, "explanation": None,
                "error": "Not enough rounds played yet for a reliable score.",
                "retries": 0, "source": "live", "live_meta": live_meta}

    attacker_pick = (attacker_roster[-1] if weakest else attacker_roster[0]) if attacker_roster else None
    defender_pick = (defender_roster[-1] if weakest else defender_roster[0]) if defender_roster else None
    for pick in (attacker_pick, defender_pick):
        if pick:
            pick["low_sample"] = False

    scores = {"attacker": attacker_pick, "defender": defender_pick}
    explanation = _explain_roster_evaluation(question, scores, roles_by_operator, coaching_signals)

    return {"scores": scores, "explanation": explanation, "error": fetch["error"],
            "retries": 0, "source": "live", "live_meta": live_meta}


def extract_sql(text: str) -> str:
    """Strip markdown fences if the model included them despite instructions."""
    text = text.strip()
    # Remove ```sql ... ``` or ``` ... ``` wrappers
    text = re.sub(r"^```(?:sql)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text)
    return text.strip()


_ALLOWED_SQL_STARTS = ("select", "with")


def validate_generated_sql(sql: str) -> None:
    """Guardrail layer 3 (issue #24): reject anything that isn't exactly one
    SELECT/WITH statement before it reaches the database. Deliberately naive
    (no SQL parser): a false rejection just raises, and the caller's retry
    loop feeds the message back to the model, which regenerates. Also blocks
    the SET statement that could undo the connection's read-only mode."""
    stripped = sql.strip()
    if not stripped:
        raise ValueError("Generated SQL was rejected: it is empty.")
    body = stripped[:-1].rstrip() if stripped.endswith(";") else stripped
    if ";" in body:
        raise ValueError(
            "Generated SQL was rejected: it must be a single SELECT/WITH "
            "statement, but more than one statement was found."
        )
    if not body:
        raise ValueError("Generated SQL was rejected: it contains no statement.")
    first_word = body.split(None, 1)[0].lower()
    if first_word not in _ALLOWED_SQL_STARTS:
        raise ValueError(
            "Generated SQL was rejected: only a single SELECT/WITH query is "
            f"allowed, got a statement starting with {first_word!r}."
        )


def run_query(sql: str) -> List[Dict]:
    validate_generated_sql(sql)
    conn = get_agent_conn()
    try:
        cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        cur.execute(sql)
        rows = cur.fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def build_retry_prompt(question: str, schema: str, failed_sql: str, error: str) -> str:
    return (
        f"{schema}\n\n"
        f"Question: {question}\n\n"
        f"The following SQL query failed:\n{failed_sql}\n\n"
        f"Postgres error:\n{error}\n\n"
        f"Fix the query. Respond with ONLY the corrected SQL query — no explanation, no markdown fences."
    )


def _canonical(row: dict) -> str:
    return json.dumps(row, sort_keys=True, default=str)


def shape_live_rows(question: str, rows: List[Dict]) -> List[Dict]:
    """
    Filters/sorts already-fetched live rows down to the one(s) that answer the question
    (e.g. "most played operator" -> the single top row), using ask_model() as a selection
    step -- never a computation step. Every returned row is validated against the original
    set; if the model invents or alters a value, or its output can't be parsed, this falls
    back to returning the original rows unchanged rather than trusting unverified output.
    """
    if len(rows) <= 1:
        return rows

    original_by_canonical = {_canonical(r) for r in rows}
    prompt = f"Question: {question}\n\nRows:\n{json.dumps(rows, default=str)}"
    raw = ask_model(prompt, system=SHAPE_SYSTEM_PROMPT)

    try:
        text = re.sub(r"^```(?:json)?\s*", "", raw.strip(), flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
        shaped = json.loads(text.strip())
        if not isinstance(shaped, list) or not shaped:
            return rows
        if not all(_canonical(r) in original_by_canonical for r in shaped):
            return rows  # model altered/invented a row -- don't trust it
        return shaped
    except (json.JSONDecodeError, ValueError, TypeError) as e:
        logger.warning("shape_live_rows: model output failed to parse/validate (%s), "
                        "falling back to original rows", e)
        return rows


def narrate_rows(question: str, rows: List[Dict]) -> Optional[str]:
    """
    Turns already-fetched rows into a 1-3 sentence coach-voice prose answer to the question,
    using ask_model() as a phrasing step -- never a computation step. Additive: callers attach
    the result as an extra field and every consumer falls back to rendering the raw rows when
    this returns None. Never raises: empty model output, output over NARRATION_MAX_CHARS
    (a ramble or the rows dumped back), or any exception folds into returning None, matching
    every other LLM-calling function's contract in this codebase. At most NARRATION_MAX_ROWS
    rows are sent to the model; the prompt states the true total so the model can mention it.
    """
    if not rows:
        return None

    shown = rows[:NARRATION_MAX_ROWS]
    note = ""
    if len(rows) > NARRATION_MAX_ROWS:
        note = f"\n\nNote: these are the first {NARRATION_MAX_ROWS} of {len(rows)} total rows."
    prompt = f"Question: {question}\n\nRows:\n{json.dumps(shown, default=str)}{note}"

    try:
        narration = ask_model(prompt, system=NARRATION_SYSTEM_PROMPT, temperature=1.0).strip()
        if not narration or len(narration) > NARRATION_MAX_CHARS:
            return None
        return narration
    except Exception:
        logger.exception("narrate_rows failed")
        return None


def answer_live(question: str, classification: dict) -> dict:
    """
    Returns {"sql": None, "rows": [...], "error": str|None, "retries": 0, "source": "live",
             "live_meta": {"usernames", "platform", "stat_type", "cache_hit", "stale",
                           "fetched_at", "platform_assumed"}}.
    Handles 1 or 2 usernames (2 = a comparison question); each returned row is tagged with a
    "player" field so a comparison's rows can be told apart. Never lets an exception escape --
    all failure modes fold into "error".
    For stat_type "season_history", rows are filtered to one playlist (the classification's
    "playlist" or DEFAULT_SEASON_PLAYLIST); zero matching rows is an error, never a
    mixed-playlist fallback. The filtered rows are then deterministically capped to each
    player's most recent SEASON_HISTORY_MAX_SEASONS seasons (newest first) and returned as-is,
    bypassing shape_live_rows() entirely -- a trend question ("how has my rank changed") needs
    several seasons back, not the single row shape_live_rows()'s LLM selection step tends to
    narrow down to.
    """
    usernames = classification.get("usernames") or []
    stat_type = classification.get("stat_type") or "stats"
    platform = classification.get("platform")
    platform_assumed = platform is None
    platform = platform or DEFAULT_LIVE_PLATFORM

    if not usernames:
        return {
            "sql": None, "rows": [], "retries": 0, "source": "live",
            "error": "Which player? Please give me your gamertag and platform (PC/PSN/Xbox).",
            "live_meta": {"usernames": [], "platform": platform, "stat_type": stat_type,
                          "cache_hit": False, "stale": False, "fetched_at": None,
                          "platform_assumed": platform_assumed},
        }

    per_user = {u: get_live_stats(u, platform, stat_type) for u in usernames}
    errors = [f"{u}: {r['error']}" for u, r in per_user.items() if r["error"]]

    combined_rows = [
        {**row, "player": u}
        for u, r in per_user.items()
        for row in r["rows"]
    ]

    if not combined_rows:
        error = "; ".join(errors) if errors else "No data returned."
        if platform_assumed:
            error += f" (assumed platform '{platform}' since none was specified — try naming PC/PSN/Xbox explicitly.)"
        return {
            "sql": None, "rows": [], "retries": 0, "source": "live", "error": error,
            "live_meta": {"usernames": usernames, "platform": platform, "stat_type": stat_type,
                          "cache_hit": False, "stale": False, "fetched_at": None,
                          "platform_assumed": platform_assumed},
        }

    if stat_type == "season_history":
        playlist = classification.get("playlist") or DEFAULT_SEASON_PLAYLIST
        filtered = [r for r in combined_rows if r.get("playlist") == playlist]
        if not filtered:
            return {
                "sql": None, "rows": [], "retries": 0, "source": "live",
                "error": f"No {playlist} season data for {', '.join(usernames)}.",
                "live_meta": {
                    "usernames": usernames, "platform": platform, "stat_type": stat_type,
                    "cache_hit": any(r["cache_hit"] for r in per_user.values()),
                    "stale": any(r["stale"] for r in per_user.values()),
                    "fetched_at": next((r["fetched_at"] for r in per_user.values() if r["fetched_at"]), None),
                    "platform_assumed": platform_assumed,
                },
            }
        # Cap per-player, not on the combined list -- otherwise a two-player comparison could
        # silently drop one player's seasons entirely if the other player's rows interleave
        # more recent seasons ahead of them.
        by_player: Dict[str, list] = {}
        for r in filtered:
            by_player.setdefault(r["player"], []).append(r)
        combined_rows = [
            r
            for u in usernames
            for r in sorted(by_player.get(u, []), key=lambda row: row["season"], reverse=True)[
                :SEASON_HISTORY_MAX_SEASONS
            ]
        ]

    if stat_type == "season_history":
        rows = combined_rows
    else:
        rows = shape_live_rows(question, combined_rows)
    error = "; ".join(errors) if errors else None

    return {
        "sql": None, "rows": rows, "error": error, "retries": 0, "source": "live",
        "live_meta": {
            "usernames": usernames, "platform": platform, "stat_type": stat_type,
            "cache_hit": any(r["cache_hit"] for r in per_user.values()),
            "stale": any(r["stale"] for r in per_user.values()),
            "fetched_at": next((r["fetched_at"] for r in per_user.values() if r["fetched_at"]), None),
            "platform_assumed": platform_assumed,
        },
    }


def answer_match_detail(question: str, username: str) -> dict:
    """
    Returns {"sql": None, "rows": [], "match_detail": dict|None, "explanation": str|None,
             "error": str|None, "retries": 0, "source": "replay_match_detail"}.
    Rich round-by-round detail for username's single most recent ingested match, dispatched
    from answer_match_history() when the question asks about exactly one match. Never raises --
    matches every other live-data function's contract in this codebase.
    """
    detail = get_match_detail(username)
    if detail is None:
        return {
            "sql": None, "rows": [], "match_detail": None, "explanation": None,
            "retries": 0, "source": "replay_match_detail",
            "error": f"No ingested match history found for {username}.",
        }

    explanation = _explain_match_detail(question, detail)
    return {
        "sql": None, "rows": [], "match_detail": detail, "explanation": explanation,
        "error": None, "retries": 0, "source": "replay_match_detail",
    }


def answer_match_history(question: str, classification: dict) -> dict:
    """
    Returns {"sql": None, "rows": [...], "error": str|None, "retries": 0,
             "source": "replay_match_history"}.
    Answers "last N matches" style questions from locally ingested replay data -- 100% local
    Postgres, never calls the external r6data API. Single-player only: if classification
    contains anything other than exactly one username, returns an error rather than guessing
    which player to answer for (mirrors answer_evaluation()'s single-player-only scoping).
    Never raises -- matches every other live-data function's contract in this codebase.
    """
    usernames = classification.get("usernames") or []

    if len(usernames) != 1:
        return {
            "sql": None, "rows": [], "retries": 0, "source": "replay_match_history",
            "error": "Match history is only supported for one player at a time.",
        }

    username = usernames[0]
    match_count = classification.get("match_count")
    n = match_count if isinstance(match_count, int) and match_count > 0 else None
    mode = classification.get("mode")

    if n == 1 and mode is None:
        return answer_match_detail(question, username)

    rows = get_match_history(username, n, mode)

    if not rows:
        mode_note = f" in {mode}" if mode else ""
        return {
            "sql": None, "rows": [], "retries": 0, "source": "replay_match_history",
            "error": f"No ingested match history found for {username}{mode_note}.",
        }

    return {"sql": None, "rows": rows, "error": None, "retries": 0,
            "source": "replay_match_history"}


def _attach_narration(question: str, result: dict) -> dict:
    """Additively attach coach-voice prose to rows-type results. Evaluation results carry
    "scores" (their prose is the existing "explanation") and are skipped; so are errored,
    empty-rows, and out_of_scope results. Mutates and returns `result` for return-site use."""
    if (
        result.get("source") in ("sql", "live", "replay_match_history")
        and "scores" not in result
        and result.get("rows")
        and result.get("error") is None
    ):
        result["narration"] = narrate_rows(question, result["rows"])
    return result


def _log_answer_summary(question: str, classification: dict, result: dict, *,
                         classify_ms: int, total_ms: int,
                         fetch_ms: Optional[int] = None,
                         narrate_ms: Optional[int] = None) -> None:
    parts = [f'question="{question[:80]}"', f"intent={classification.get('intent')}"]
    if classification.get("stat_type"):
        parts.append(f"stat_type={classification['stat_type']}")
    parts.append(f"source={result.get('source')}")
    if "retries" in result:
        parts.append(f"retries={result['retries']}")
    parts.append(f"classify_ms={classify_ms}")
    if fetch_ms is not None:
        parts.append(f"fetch_ms={fetch_ms}")
    if narrate_ms is not None:
        parts.append(f"narrate_ms={narrate_ms}")
    parts.append(f"total_ms={total_ms}")
    parts.append(f"error={result.get('error')}")
    logger.info("answer " + " ".join(parts))


def answer(question: str, verbose: bool = False, max_retries: int = 2, narrate: bool = True,
           default_username: Optional[str] = None) -> dict:
    """
    Returns {sql, rows, error, retries, source, live_meta, narration}.
    error is None on success, a string on failure after all retries are exhausted.
    retries is the number of retry attempts used (0 = succeeded on the first try).
    source is "sql" (default, historical dataset), "live" (a specific player's live stats),
    "replay_match_history" (locally ingested replay data), or "out_of_scope".
    live_meta is only present when source == "live".
    narration is only present on sql/live results that returned rows without an error:
    a 1-3 sentence coach-voice prose answer, or None when narration failed (consumers
    fall back to rendering the raw rows). Pass narrate=False to skip narration entirely
    (no "narration" key at all) -- for callers like the eval runners that never read it
    and would otherwise pay for a discarded ask_model() call on every case.
    default_username is the chat UI's signed-in gamertag; only consulted when a live_player
    question names nobody -- deterministic backfill, no prompt changes.

    Logs one INFO "answer ..." summary line per call (intent, source, retries, per-phase
    timing) right before returning -- see docs/superpowers/specs/2026-07-11-logging-design.md.
    """
    start = time.monotonic()
    classification = classify_intent(question)
    classify_ms = round((time.monotonic() - start) * 1000)

    if (
        classification["intent"] == "live_player"
        and not classification.get("usernames")
        and default_username
    ):
        classification["usernames"] = [default_username]

    if classification["intent"] == "out_of_scope":
        if verbose:
            print(f"\n[routed to OUT OF SCOPE] {classification}\n")
        result = {
            "sql": None, "rows": [], "retries": 0, "source": "out_of_scope",
            "error": "That's outside what I can help with — I only answer questions about "
                     "Rainbow Six Siege stats, operators, weapons, maps, and players.",
        }
        _log_answer_summary(question, classification, result, classify_ms=classify_ms,
                             total_ms=round((time.monotonic() - start) * 1000))
        return result

    if classification["intent"] == "live_player":
        if verbose:
            print(f"\n[routed to LIVE player lookup] {classification}\n")
        fetch_start = time.monotonic()
        if classification.get("stat_type") == "evaluation":
            result = answer_evaluation(question, classification)
            fetch_ms = round((time.monotonic() - fetch_start) * 1000)
            _log_answer_summary(question, classification, result, classify_ms=classify_ms,
                                 fetch_ms=fetch_ms,
                                 total_ms=round((time.monotonic() - start) * 1000))
            return result
        if classification.get("stat_type") == "match_history":
            match_result = answer_match_history(question, classification)
            fetch_ms = round((time.monotonic() - fetch_start) * 1000)
            narrate_ms = None
            if narrate:
                narrate_start = time.monotonic()
                match_result = _attach_narration(question, match_result)
                narrate_ms = round((time.monotonic() - narrate_start) * 1000)
            _log_answer_summary(question, classification, match_result, classify_ms=classify_ms,
                                 fetch_ms=fetch_ms, narrate_ms=narrate_ms,
                                 total_ms=round((time.monotonic() - start) * 1000))
            return match_result
        live_result = answer_live(question, classification)
        fetch_ms = round((time.monotonic() - fetch_start) * 1000)
        narrate_ms = None
        if narrate:
            narrate_start = time.monotonic()
            live_result = _attach_narration(question, live_result)
            narrate_ms = round((time.monotonic() - narrate_start) * 1000)
        _log_answer_summary(question, classification, live_result, classify_ms=classify_ms,
                             fetch_ms=fetch_ms, narrate_ms=narrate_ms,
                             total_ms=round((time.monotonic() - start) * 1000))
        return live_result

    schema = get_schema_context(question)
    prompt = f"{schema}\n\nQuestion: {question}"
    generated_sql = extract_sql(ask_model(prompt, system=SYSTEM_PROMPT))

    fetch_start = time.monotonic()
    for attempt in range(max_retries + 1):
        if verbose:
            print(f"\n[SQL attempt {attempt}]\n{generated_sql}\n")
        try:
            rows = run_query(generated_sql)
            fetch_ms = round((time.monotonic() - fetch_start) * 1000)
            sql_result = {"sql": generated_sql, "rows": rows, "error": None,
                          "retries": attempt, "source": "sql"}
            narrate_ms = None
            if narrate:
                narrate_start = time.monotonic()
                sql_result = _attach_narration(question, sql_result)
                narrate_ms = round((time.monotonic() - narrate_start) * 1000)
            _log_answer_summary(question, classification, sql_result, classify_ms=classify_ms,
                                 fetch_ms=fetch_ms, narrate_ms=narrate_ms,
                                 total_ms=round((time.monotonic() - start) * 1000))
            return sql_result
        except Exception as e:
            error = str(e)
            if attempt == max_retries:
                logger.exception("answer(): SQL generation failed after %d retries", attempt)
                fetch_ms = round((time.monotonic() - fetch_start) * 1000)
                error_result = {"sql": generated_sql, "rows": [], "error": error,
                                "retries": attempt, "source": "sql"}
                _log_answer_summary(question, classification, error_result,
                                     classify_ms=classify_ms, fetch_ms=fetch_ms,
                                     total_ms=round((time.monotonic() - start) * 1000))
                return error_result
            logger.warning("answer(): SQL attempt %d failed, retrying: %s", attempt, error)
            retry_prompt = build_retry_prompt(question, schema, generated_sql, error)
            generated_sql = extract_sql(ask_model(retry_prompt, system=SYSTEM_PROMPT))


def resolve_followup(history: List[Dict[str, str]], question: str) -> str:
    """
    Rewrites `question` into a fully self-contained standalone question using `history` (a
    list of {"question": str, "answer": str} pairs from earlier turns in this conversation),
    so downstream classify_intent()/answer() never need conversation context of their own.
    Returns `question` unchanged -- with zero ask_model() calls -- when `history` is empty,
    which is the common case for a conversation's first turn. Never raises: any failure folds
    into returning the original, unmodified question, matching every other LLM-calling
    function's contract in this codebase.

    The model's output is validated before being trusted, the same defensive pattern
    classify_intent()/shape_live_rows() already use elsewhere in this file: if it doesn't look
    like a question (doesn't end in "?"), that's treated as a failed resolution -- e.g. the
    model answering the question directly instead of rewriting it -- and falls back to the
    original, unresolved follow-up rather than passing non-question text downstream.
    """
    if not history:
        return question

    transcript = "\n\n".join(
        f"Q: {turn['question']}\nA: {turn['answer']}" for turn in history
    )
    prompt = f"Conversation so far:\n{transcript}\n\nFollow-up question: {question}"

    try:
        resolved = ask_model(prompt, system=FOLLOWUP_RESOLUTION_SYSTEM_PROMPT).strip()
        if not resolved or not resolved.endswith("?"):
            return question
        return resolved
    except Exception:
        logger.exception("resolve_followup failed")
        return question


def main():
    import sys
    logging_config.configure_logging()
    if len(sys.argv) < 2:
        print("Usage: python agent/agent.py \"your question here\"")
        sys.exit(1)

    replay_ingest.sync_replays(os.getenv("R6_REPLAY_DIR"))

    question = " ".join(sys.argv[1:])
    print(f"Question: {question}\n")

    result = answer(question, verbose=True)

    if result.get("source") == "out_of_scope":
        print(result["error"])
        return

    if result.get("source") == "live":
        meta = result["live_meta"]
        note = f"[live: {', '.join(meta['usernames'])}@{meta['platform']}"
        if meta["platform_assumed"]:
            note += " (assumed)"
        note += f", cache_hit={meta['cache_hit']}, stale={meta['stale']}]"
        print(note)
    elif result["retries"]:
        print(f"(self-corrected after {result['retries']} retry attempt(s))")

    if result["error"]:
        print(f"Error: {result['error']}")
    elif "scores" in result:
        scores = result["scores"]
        if scores and ("attacker" in scores or "defender" in scores):
            for side_key in ("attacker", "defender"):
                pick = scores.get(side_key)
                if pick:
                    print(f"{side_key.capitalize()}: {pick['operator']} -- {pick['total']}/100")
        elif scores:
            print(f"{scores['operator']}: {scores['total']}/100")
        if result.get("explanation"):
            print(f"\n{result['explanation']}")
    elif "match_detail" in result:
        detail = result["match_detail"]
        if detail:
            print(f"{detail['map']} ({detail['mode']}) -- {detail['blue_score']}-{detail['orange_score']}, "
                  f"{len(detail['rounds'])} round(s) tracked")
        if result.get("explanation"):
            print(f"\n{result['explanation']}")
    else:
        if result.get("narration"):
            print(f"{result['narration']}\n")
        rows = result["rows"]
        print(f"{len(rows)} row(s) returned:")
        for row in rows[:20]:
            print(" ", row)
        if len(rows) > 20:
            print(f"  ... and {len(rows) - 20} more")


if __name__ == "__main__":
    main()
