"""Ranking a player's maps from weakest to strongest.

Shot accuracy alone was the old ranking, and it is not what a player means by their worst map.
It also misleads: on the reference profile Chalet had the lowest accuracy of any map while the
player won two thirds of their Chalet matches.

Win rate is what they mean, but on replay-sized samples (one to three matches per map) a raw
win rate is only ever 0, 50 or 100. So each component is shrunk toward the player's own overall
figure in proportion to how much data backs it, and the two are then blended. A map with one
match barely moves off the player's baseline; a map with several pulls further.
"""

from typing import Dict, List, Optional

# Weights over the two 0-100 components. Win rate leads because it is what the question means;
# accuracy is the tiebreaker and is measured over more events, so it is the steadier of the two.
WEIGHT_WIN_RATE = 0.6
WEIGHT_ACCURACY = 0.4

# Shrinkage strength, in the units each component is counted in. A map needs roughly this much
# data before its own figure outweighs the player's baseline.
SHRINK_ROUNDS = 6.0
SHRINK_MATCHES = 3.0

# How far the weakest map must sit below the runner-up, as a fraction of the whole spread,
# before the answer may call it clearly the worst rather than one of several close together.
CLEAR_MARGIN_FRACTION = 0.12


def _shrink(value: float, n: float, baseline: float, strength: float) -> float:
    """A sample-weighted blend of a map's own figure and the player's overall one."""
    return (n * value + strength * baseline) / (n + strength)


def composite_score(win_rate: Optional[float], matches: int, accuracy: float, rounds: int,
                    baseline_win_rate: float, baseline_accuracy: float) -> float:
    """0-100, higher is stronger. A map with no resolved results falls back to the player's
    baseline win rate, so it is ranked on accuracy alone rather than treated as a loss."""
    effective_win_rate = baseline_win_rate if win_rate is None else win_rate
    shrunk_win = _shrink(effective_win_rate, matches, baseline_win_rate, SHRINK_MATCHES)
    shrunk_acc = _shrink(accuracy, rounds, baseline_accuracy, SHRINK_ROUNDS)
    return round(WEIGHT_WIN_RATE * shrunk_win + WEIGHT_ACCURACY * shrunk_acc, 2)


def rank_maps(entries: List[Dict], baseline_win_rate: float,
              baseline_accuracy: float) -> List[Dict]:
    """Weakest first. Each entry needs map/accuracy/rounds and may carry win_rate/matches;
    each returned entry gains a "score"."""
    ranked = [
        {**e, "score": composite_score(e.get("win_rate"), e.get("matches") or 0,
                                       e["accuracy"], e["rounds"],
                                       baseline_win_rate, baseline_accuracy)}
        for e in entries
    ]
    ranked.sort(key=lambda e: (e["score"], e["map"]))
    return ranked


def has_clear_weakest(ranked: List[Dict]) -> bool:
    """False when the bottom two are close enough that naming one is overstating the data --
    the "weakest by a wide margin" claim over a 0.66-point gap this exists to prevent."""
    if len(ranked) < 2:
        return False
    spread = ranked[-1]["score"] - ranked[0]["score"]
    if spread <= 0:
        return False
    return (ranked[1]["score"] - ranked[0]["score"]) / spread >= CLEAR_MARGIN_FRACTION
