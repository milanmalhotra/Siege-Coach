"""
Deterministic scoring for the Siege Coach Impact Score (Phase 3.5.4).
Pure functions only -- no DB, API, or LLM calls -- so this module is unit-testable in
isolation from live_stats.py's fetch/cache logic and evaluation_flow.py's explanation step.
"""

from typing import Dict, List, Optional

MIN_ROUNDS_PLAYED = 20
TOP_N_MOST_PLAYED = 10

COMPONENT_WEIGHTS = {
    "win_rate": 38,
    "entry_success_rate": 23,
    "kd": 15,
    "survival_rate": 8,
    "clutch_rate": 8,
    "headshot_percent": 8,
}


def _win_rate_tier(value: float) -> Optional[str]:
    """Bands sourced from R6S_Player_Evaluation_Knowledge_Base.md. The doc leaves two gaps
    (45-48 and 62-65) undefined; those return None rather than an invented label."""
    if value < 45:
        return "Poor"
    if 48 <= value < 53:
        return "Average"
    if 53 <= value < 58:
        return "Good"
    if 58 <= value < 62:
        return "Very Good"
    if value >= 65:
        return "Exceptional"
    return None


def _kd_tier(value: float) -> Optional[str]:
    """Bands sourced from R6S_Player_Evaluation_Knowledge_Base.md. Like win rate, the doc
    leaves a gap undefined (0.8-0.9); that gap returns None rather than an invented label."""
    if value < 0.8:
        return "Poor"
    if 0.9 <= value < 1.0:
        return "Average"
    if 1.0 <= value < 1.15:
        return "Good"
    if 1.15 <= value < 1.3:
        return "Very Good"
    if value >= 1.3:
        return "Excellent"
    return None


def _normalize_kd(kd: float) -> float:
    """K/D is the only kept metric that isn't already a 0-100 percentage. Linearly maps it
    onto a 0-100 scale anchored on the two sourced K/D boundaries (0.8 = Poor ceiling,
    1.3 = Excellent floor) so it can combine with the percentage metrics in a weighted total.
    Clamped outside that range."""
    return max(0.0, min(100.0, (kd - 0.8) / (1.3 - 0.8) * 100))


def score_operator(row: dict) -> dict:
    """
    Given one normalized operator_stats row (must include: kd, match_win_percent,
    first_bloods, first_deaths, rounds_played, deaths, clutches, clutches_lost,
    headshot_percent, side), returns:
    {"components": {metric_name: {"value": float, "weight": int, "tier": str|None}, ...},
     "total": float, "excluded_components": [metric_name, ...]}
    A component whose denominator is undefined (no entry attempts or no clutch situations
    recorded) is excluded from "components" and listed in "excluded_components" -- its weight
    is proportionally redistributed across the remaining components by computing the weighted
    average over only the included ones, rather than scoring it as 0. Entry Success Rate is
    additionally excluded outright for any row where side != "Attacker" -- it's an
    attacker-framed metric (opening kills/deaths when entering a site), so Defenders never
    have it scored regardless of data availability.
    """
    components: Dict[str, dict] = {}
    excluded: List[str] = []

    components["win_rate"] = {
        "value": round(row["match_win_percent"], 2),
        "weight": COMPONENT_WEIGHTS["win_rate"],
        "tier": _win_rate_tier(row["match_win_percent"]),
    }

    if row["side"] == "Attacker":
        entry_denom = row["first_bloods"] + row["first_deaths"]
        if entry_denom > 0:
            value = row["first_bloods"] / entry_denom * 100
            components["entry_success_rate"] = {
                "value": round(value, 2),
                "weight": COMPONENT_WEIGHTS["entry_success_rate"],
                "tier": None,
            }
        else:
            excluded.append("entry_success_rate")
    else:
        # Entry Success Rate is an attacker-framed metric (opening kills/deaths when entering
        # a site) -- excluded for Defenders entirely, not just when data is missing.
        excluded.append("entry_success_rate")

    components["kd"] = {
        "value": round(_normalize_kd(row["kd"]), 2),
        "weight": COMPONENT_WEIGHTS["kd"],
        "tier": _kd_tier(row["kd"]),
    }

    survival_value = (row["rounds_played"] - row["deaths"]) / row["rounds_played"] * 100
    components["survival_rate"] = {
        "value": round(survival_value, 2),
        "weight": COMPONENT_WEIGHTS["survival_rate"],
        "tier": None,
    }

    clutch_denom = row["clutches"] + row["clutches_lost"]
    if clutch_denom > 0:
        value = row["clutches"] / clutch_denom * 100
        components["clutch_rate"] = {
            "value": round(value, 2),
            "weight": COMPONENT_WEIGHTS["clutch_rate"],
            "tier": None,
        }
    else:
        excluded.append("clutch_rate")

    components["headshot_percent"] = {
        "value": round(row["headshot_percent"], 2),
        "weight": COMPONENT_WEIGHTS["headshot_percent"],
        "tier": None,
    }

    total_weight = sum(c["weight"] for c in components.values())
    weighted_sum = sum(c["value"] * c["weight"] for c in components.values())
    total = round(weighted_sum / total_weight, 2) if total_weight > 0 else 0.0

    return {"components": components, "total": total, "excluded_components": excluded}


def score_roster(
    rows: List[dict], min_rounds: int = MIN_ROUNDS_PLAYED, top_n: int = TOP_N_MOST_PLAYED
) -> List[dict]:
    """
    Scores a player's most-played operators: filters to rows with rounds_played >= min_rounds,
    then keeps only the top_n of those by rounds_played. The top_n cap exists because a barely-
    qualifying, high-variance operator (e.g. 21 rounds with a lucky win streak) can otherwise
    out-rank operators with hundreds of rounds on a single noisy stat -- restricting roster-wide
    comparisons to a player's most-played operators keeps them grounded in real sample size.
    Returns a list of {"operator": str, "side": str, **score_operator(row)}, sorted by "total"
    descending.
    """
    eligible = [row for row in rows if row["rounds_played"] >= min_rounds]
    most_played = sorted(eligible, key=lambda r: r["rounds_played"], reverse=True)[:top_n]
    scored = [
        {"operator": row["operator"], "side": row["side"], **score_operator(row)}
        for row in most_played
    ]
    return sorted(scored, key=lambda s: s["total"], reverse=True)
