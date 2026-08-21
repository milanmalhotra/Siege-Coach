"""Composite map ranking in siege_coach_backend/domain/map_weakness.py (issue #282)."""

import pytest

from siege_coach_backend.domain.map_weakness import (
    composite_score, has_clear_weakest, rank_maps)

BASE_WIN, BASE_ACC = 56.5, 16.69


def test_a_low_accuracy_map_the_player_wins_on_is_not_the_weakest():
    """The bug this exists to fix: Chalet had the worst accuracy of any map and the player won
    two thirds of their Chalet matches, yet it was called the weakest by a wide margin."""
    ranked = rank_maps([
        {"map": "Chalet", "accuracy": 10.05, "rounds": 6, "win_rate": 66.7, "matches": 3},
        {"map": "Calypso Casino", "accuracy": 13.15, "rounds": 3, "win_rate": 0.0, "matches": 2},
    ], BASE_WIN, BASE_ACC)
    assert ranked[0]["map"] == "Calypso Casino"


def test_a_single_match_cannot_bottom_the_list_on_one_loss():
    """Shrinkage: one 0% map with a single match must rank above a 0% map with three."""
    ranked = rank_maps([
        {"map": "OneLoss", "accuracy": 16.69, "rounds": 3, "win_rate": 0.0, "matches": 1},
        {"map": "ThreeLosses", "accuracy": 16.69, "rounds": 3, "win_rate": 0.0, "matches": 3},
    ], BASE_WIN, BASE_ACC)
    assert [e["map"] for e in ranked] == ["ThreeLosses", "OneLoss"]


def test_an_unresolved_win_rate_falls_back_to_the_baseline_not_a_loss():
    with_none = composite_score(None, 0, 16.69, 3, BASE_WIN, BASE_ACC)
    as_loss = composite_score(0.0, 2, 16.69, 3, BASE_WIN, BASE_ACC)
    assert with_none > as_loss


def test_win_rate_outweighs_accuracy():
    wins_badly_aims = composite_score(100.0, 3, 5.0, 6, BASE_WIN, BASE_ACC)
    loses_well_aims = composite_score(0.0, 3, 40.0, 6, BASE_WIN, BASE_ACC)
    assert wins_badly_aims > loses_well_aims


def test_more_data_moves_a_map_further_from_the_baseline():
    few = composite_score(0.0, 1, 5.0, 3, BASE_WIN, BASE_ACC)
    many = composite_score(0.0, 8, 5.0, 30, BASE_WIN, BASE_ACC)
    assert many < few


def test_ranking_is_weakest_first_and_stable_on_ties():
    ranked = rank_maps([
        {"map": "Bravo", "accuracy": 10.0, "rounds": 4, "win_rate": 50.0, "matches": 2},
        {"map": "Alpha", "accuracy": 10.0, "rounds": 4, "win_rate": 50.0, "matches": 2},
    ], BASE_WIN, BASE_ACC)
    assert [e["map"] for e in ranked] == ["Alpha", "Bravo"]


def test_a_clear_gap_is_reported_as_clear():
    ranked = rank_maps([
        {"map": "Terrible", "accuracy": 5.0, "rounds": 6, "win_rate": 0.0, "matches": 4},
        {"map": "Fine", "accuracy": 25.0, "rounds": 6, "win_rate": 75.0, "matches": 4},
        {"map": "Great", "accuracy": 30.0, "rounds": 6, "win_rate": 100.0, "matches": 4},
    ], BASE_WIN, BASE_ACC)
    assert has_clear_weakest(ranked) is True


def test_a_near_tie_at_the_bottom_is_not_a_clear_weakest():
    """The 0.66-point gap that was narrated as "by a wide margin"."""
    ranked = rank_maps([
        {"map": "Chalet", "accuracy": 10.05, "rounds": 6, "win_rate": 50.0, "matches": 2},
        {"map": "Oregon", "accuracy": 10.71, "rounds": 6, "win_rate": 50.0, "matches": 2},
        {"map": "Lair", "accuracy": 36.33, "rounds": 6, "win_rate": 100.0, "matches": 2},
    ], BASE_WIN, BASE_ACC)
    assert has_clear_weakest(ranked) is False


@pytest.mark.parametrize("ranked", [[], [{"map": "Only", "score": 10.0}]])
def test_one_map_or_none_is_never_a_clear_weakest(ranked):
    assert has_clear_weakest(ranked) is False
