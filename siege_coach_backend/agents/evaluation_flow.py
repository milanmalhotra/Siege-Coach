"""Evaluation agent: Impact Score explanation orchestration -- deterministic scoring
(domain.impact_score) plus an LLM explanation layer."""

import json
import logging
from typing import Dict, List, Optional

import psycopg2
import psycopg2.extras

from siege_coach_backend.data.connection import get_conn
from siege_coach_backend.data.live_stats import DEFAULT_LIVE_PLATFORM, get_live_stats
from siege_coach_backend.data.replay_ingest import get_coaching_signals
from siege_coach_backend.agents.narration import run_explanation_model
import siege_coach_backend.domain.impact_score as evaluation

logger = logging.getLogger(__name__)

_EVALUATION_SCOPE_RULES = """- Scope. The score breakdown covers only the operator named above. The "coaching_signals"
  section does NOT -- it is computed across every match this player has recorded, on every
  operator they play, so never present a coaching signal as if it belonged to one operator.
  The only map-aware fields anywhere here are "weakest_map" and "map_accuracy". Nothing else
  can be narrowed to a map, a specific opponent, a playlist, or a date range, so if the
  question names one of those, say plainly that these are the player's overall numbers rather
  than restating a figure as though it described that slice.
- You have no data about any other player. Never compare this player to an average player, to
  a typical player at their rank, to "most players", or to the community -- there is no
  population in this app to compare against. If the question asks for that comparison, say the
  app cannot make it, and offer the two it can: against their own other operators, and against
  their own past matches."""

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
  (shot accuracy trends by side, engagement win rate when shooting first vs. not, weakest map,
  engagement win rate when holding an angle vs. wide-swinging) to make the explanation more
  concrete -- but never let it override or contradict the numeric score breakdown above. If no
  "coaching_signals" section is present, don't mention shot accuracy, engagement timing, or
  map-specific patterns at all -- there isn't enough replay data yet to say anything reliable
  about them.
- Keep the explanation to 2-4 sentences.
""" + _EVALUATION_SCOPE_RULES + """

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
  (shot accuracy trends by side, engagement win rate when shooting first vs. not, weakest map,
  engagement win rate when holding an angle vs. wide-swinging) to make the explanation more
  concrete -- but never let it override or contradict the numeric score breakdown above. If no
  "coaching_signals" section is present, don't mention shot accuracy, engagement timing, or
  map-specific patterns at all -- there isn't enough replay data yet to say anything reliable
  about them.
- Keep the explanation to 2-5 sentences total.
""" + _EVALUATION_SCOPE_RULES + """

Respond with ONLY the explanation text, no markdown, no preamble."""

_WEAKNESS_KEYWORDS = ("weak", "worst", "struggl")
_ATTACKER_KEYWORDS = ("attack",)
_DEFENDER_KEYWORDS = ("defender", "defense", "defence")


def _wants_weakest_operator(question: str, polarity: Optional[str] = None) -> bool:
    """The classifier judges which end of the roster the question means, since "what am I bad
    at" and "which op is holding me back" carry none of the keywords. The keyword list stays as
    the floor for when classification returns nothing -- a parse failure, or a caller that
    never classified at all."""
    if polarity in ("best", "weakest"):
        return polarity == "weakest"
    return any(kw in question.lower() for kw in _WEAKNESS_KEYWORDS)


def _wants_specific_side(question: str) -> Optional[str]:
    q = question.lower()
    wants_atk = any(kw in q for kw in _ATTACKER_KEYWORDS)
    wants_def = any(kw in q for kw in _DEFENDER_KEYWORDS)
    if wants_atk and not wants_def:
        return "Attacker"
    if wants_def and not wants_atk:
        return "Defender"
    return None  # neither or both mentioned -> default to a both-sides answer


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


def _roster_average_components(roster: List[dict]) -> Optional[Dict[str, float]]:
    """Per-component average value across a scored same-side roster (issue #213) -- the
    radar's reference polygon, so a 55 and a 75 don't look alike at a glance. The player's
    own other operators on that side are the baseline (not a global player population, which
    this app has no data source for). Frontend-only: never reaches the explanation prompt.
    A component is averaged only over the roster entries that actually have it (e.g.
    clutch_rate is excluded for an operator with zero clutch situations recorded) -- never
    treated as 0 for an entry that simply lacks the data.
    Returns None when fewer than 2 operators qualify: with just the picked operator itself,
    "average" would coincide with its own polygon and add nothing.
    """
    if len(roster) < 2:
        return None
    totals: Dict[str, List[float]] = {}
    for entry in roster:
        for key, c in entry["components"].items():
            totals.setdefault(key, []).append(c["value"])
    return {key: round(sum(vals) / len(vals), 2) for key, vals in totals.items()}


def _roster_component_ranges(roster: List[dict]) -> Optional[Dict[str, dict]]:
    """Per-component {"min", "max"} across a scored same-side roster -- the radar's axis scale.

    The axes are not comparable to each other on their own: K/D's value is normalized 0-100
    while the rest are raw percentages, so a 100 on the K/D axis means "at or above 1.3" while a
    100 elsewhere would mean 100%. An absolute quality scale is not available either -- the
    evaluation knowledge base defines bands for win rate and K/D only, which is why every other
    component carries tier None rather than an invented label.

    So each axis is scaled against the player's own roster instead, which needs no thresholds
    the data does not have and matches the reference polygon already on the chart. Frontend-only,
    matching roster_average. Returns None for the same under-2 roster that has no average.
    """
    if len(roster) < 2:
        return None
    values: Dict[str, List[float]] = {}
    for entry in roster:
        for key, component in entry["components"].items():
            values.setdefault(key, []).append(component["value"])
    return {key: {"min": round(min(v), 2), "max": round(max(v), 2)} for key, v in values.items()}


# "top 3-5" per issue #211's recommendation -- an upper bound, not a floor: a roster with
# fewer qualifying operators just returns fewer entries.
ROSTER_DISPLAY_CAP = 5


def _roster_ranking(roster: List[dict], weakest: bool = False) -> List[dict]:
    """ROSTER_DISPLAY_CAP scored operators as {"operator", "total"} pairs -- issue #211:
    score_roster() computed a full ranking then answer_evaluation() discarded everything but the
    single pick, so the player could never see runners-up or margins. Frontend-only: never
    reaches the explanation prompt, matching roster_average (issue #213).

    Taken from whichever end of score_roster()'s descending order the question is about, so the
    operator the prose names is always one of the operators the chart shows."""
    ranked = list(reversed(roster))[:ROSTER_DISPLAY_CAP] if weakest else roster[:ROSTER_DISPLAY_CAP]
    return [{"operator": r["operator"], "total": r["total"]} for r in ranked]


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
    return run_explanation_model(prompt, EVALUATION_EXPLANATION_SYSTEM_PROMPT)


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
    retried = run_explanation_model(retry_prompt, ROSTER_EVALUATION_EXPLANATION_SYSTEM_PROMPT)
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
    explanation = run_explanation_model(prompt, ROSTER_EVALUATION_EXPLANATION_SYSTEM_PROMPT)
    return _ensure_all_operators_named(explanation, sides_payload, prompt)


def _single_operator_response(
    scores: dict, role_info: dict, question: str, fetch: dict, live_meta: dict,
    coaching_signals: Optional[dict] = None,
) -> dict:
    explanation = _explain_evaluation(question, scores, role_info, coaching_signals)
    return {"scores": scores, "explanation": explanation, "error": fetch["error"],
            "warning": fetch.get("warning"), "retries": 0, "source": "live", "live_meta": live_meta}


def answer_evaluation(question: str, classification: dict) -> dict:
    """
    Returns {"scores": ..., "explanation": str|None, "error": str|None, "retries": 0,
             "source": "live", "live_meta": {...}}. warning (str|None) carries a non-fatal note
    (e.g. a stale-cache serve) alongside a still-valid score, mirroring get_live_stats()'s
    contract.

    Every flat "scores" shape also carries "roster_average" (issue #213): the per-component
    average across the player's other same-side operators (score_roster()'s output, before
    it's reduced to a single pick), for the frontend radar's reference polygon. None when
    fewer than 2 operators qualify on that side -- a self-only "average" would just coincide
    with the picked operator's own polygon. Frontend-only: never reaches the LLM prompt.

    A roster-wide (not named-operator) flat "scores" shape also carries "roster" (issue #211):
    the top ROSTER_DISPLAY_CAP scored operators as {"operator", "total"} pairs, winner
    included, for a ranked bars card beside the winner's radar -- score_roster() already
    computes the full ranking; this stops discarding it down to a single pick before the
    wire. A named-operator question isn't asking for a ranking, so it doesn't get one.
    Frontend-only: never reaches the LLM prompt, same as roster_average.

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
        side_rows = [r for r in fetch["rows"] if r["side"] == matched["side"]]
        side_roster = evaluation.score_roster(side_rows)
        scores["roster_average"] = _roster_average_components(side_roster)
        scores["roster_ranges"] = _roster_component_ranges(side_roster)
        role_info = roles_by_operator.get(scores["operator"].strip(), {"roles": [], "side": scores.get("side")})
        return _single_operator_response(scores, role_info, question, fetch, live_meta, coaching_signals)

    weakest = _wants_weakest_operator(question, classification.get("evaluation_polarity"))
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
        scores["roster_average"] = _roster_average_components(roster)
        scores["roster_ranges"] = _roster_component_ranges(roster)
        scores["roster"] = _roster_ranking(roster, weakest)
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
    for pick, roster in ((attacker_pick, attacker_roster), (defender_pick, defender_roster)):
        if pick:
            pick["low_sample"] = False
            pick["roster_average"] = _roster_average_components(roster)
            pick["roster_ranges"] = _roster_component_ranges(roster)
            pick["roster"] = _roster_ranking(roster, weakest)

    scores = {"attacker": attacker_pick, "defender": defender_pick}
    explanation = _explain_roster_evaluation(question, scores, roles_by_operator, coaching_signals)

    return {"scores": scores, "explanation": explanation, "error": fetch["error"],
            "warning": fetch.get("warning"), "retries": 0, "source": "live", "live_meta": live_meta}
