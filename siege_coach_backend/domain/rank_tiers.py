"""Ranked ladder tier names from rank points, mirroring the frontend's rankTiers.js.

r6data's own `rank` field is an internal tier ID (22 for Platinum 4), which no surface displays
and which reads like a ladder position to a player. The name has to be derived from rank points
instead, and it has to be derived server-side so narration can say what the card says.

This is a deliberate second copy of siege_coach_frontend/src/utils/rankTiers.js: the browser
needs it to render without a round trip, and narration needs it before the response is built.
Change both together, and keep test_rank_tiers.py's boundary cases in step.
"""

from typing import Optional, Tuple

TIERS = ("Copper", "Bronze", "Silver", "Gold", "Platinum", "Emerald", "Diamond")

# The ladder floor. Rank points of 0 mean "no rank yet", not a legitimately low rank.
LADDER_FLOOR = 1000
CHAMPIONS_FLOOR = 4500
DIVISION_SIZE = 100
DIVISIONS_PER_TIER = 5


def tier_and_division(rank_points: int) -> Tuple[str, int]:
    """The tier name and its 5-to-1 division for a rank-point total inside the ladder."""
    division = max(0, (rank_points - LADDER_FLOOR) // DIVISION_SIZE)
    tier = TIERS[division // DIVISIONS_PER_TIER]
    return tier, DIVISIONS_PER_TIER - (division % DIVISIONS_PER_TIER)


def tier_label(rank_points: Optional[int]) -> str:
    """The tier a player would name out loud: "Platinum 4", "Champions", "Unranked"."""
    if not rank_points:
        return "Unranked"
    if rank_points >= CHAMPIONS_FLOOR:
        return "Champions"
    tier, sub = tier_and_division(rank_points)
    return f"{tier} {sub}"


def next_division(rank_points: Optional[int]) -> Tuple[Optional[str], Optional[int]]:
    """The division directly above, and the rank points needed to reach it.

    Divisions count DOWN inside a tier, so the step up from Platinum 4 is Platinum 3. A coach
    voice reaches for that next rung unprompted; without it in the rows the number in "push into
    Platinum 3" traces back to nothing and the whole narration is dropped. Returns (None, None)
    at and above Champions, the ladder's ceiling, and while unranked.
    """
    if not rank_points or rank_points >= CHAMPIONS_FLOOR:
        return None, None
    next_floor = LADDER_FLOOR + ((rank_points - LADDER_FLOOR) // DIVISION_SIZE + 1) * DIVISION_SIZE
    return tier_label(next_floor), next_floor - rank_points
