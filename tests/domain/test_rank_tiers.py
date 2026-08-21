"""Ladder tier naming in siege_coach_backend/domain/rank_tiers.py. This is a deliberate second
copy of the frontend's rankTiers.js, so these boundary cases exist to catch the two drifting."""

import pytest

from siege_coach_backend.domain.rank_tiers import (
    next_division, tier_and_division, tier_label)


@pytest.mark.parametrize("rank_points,expected", [
    (0, "Unranked"),
    (None, "Unranked"),
    (1000, "Copper 5"),
    (1499, "Copper 1"),
    (1500, "Bronze 5"),
    (2500, "Gold 5"),
    (3000, "Platinum 5"),
    (3100, "Platinum 4"),
    (3176, "Platinum 4"),
    (3500, "Emerald 5"),
    (4000, "Diamond 5"),
    (4499, "Diamond 1"),
    (4500, "Champions"),
    (9999, "Champions"),
])
def test_tier_label_at_every_ladder_boundary(rank_points, expected):
    assert tier_label(rank_points) == expected


def test_tier_label_is_what_the_rank_card_shows():
    """The bug this exists to prevent: prose said "rank 22" beside a card reading PLATINUM 4."""
    assert tier_label(3100) == "Platinum 4"


def test_rank_points_below_the_ladder_floor_do_not_go_negative():
    assert tier_and_division(500) == ("Copper", 5)


def test_divisions_count_down_within_a_tier():
    assert [tier_label(rp) for rp in (3000, 3100, 3200, 3300, 3400)] == [
        "Platinum 5", "Platinum 4", "Platinum 3", "Platinum 2", "Platinum 1"]


# --- the rung above, so prose naming it is not dropped as an unsourced number ---

@pytest.mark.parametrize("rank_points,expected", [
    (3100, ("Platinum 3", 100)),
    (3199, ("Platinum 3", 1)),
    (3200, ("Platinum 2", 100)),
    (4400, ("Champions", 100)),
    (4499, ("Champions", 1)),
])
def test_next_division_counts_down_within_a_tier_and_up_across_one(rank_points, expected):
    assert next_division(rank_points) == expected


@pytest.mark.parametrize("rank_points", [0, None, 4500, 9999])
def test_next_division_is_none_at_the_ladder_ceiling_and_while_unranked(rank_points):
    assert next_division(rank_points) == (None, None)
