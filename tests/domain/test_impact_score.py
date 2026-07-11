import siege_coach_backend.domain.impact_score as evaluation


def test_win_rate_tier_bands():
    assert evaluation._win_rate_tier(40) == "Poor"
    assert evaluation._win_rate_tier(50) == "Average"
    assert evaluation._win_rate_tier(55) == "Good"
    assert evaluation._win_rate_tier(60) == "Very Good"
    assert evaluation._win_rate_tier(70) == "Exceptional"
    assert evaluation._win_rate_tier(46) is None  # undefined gap in the source doc
    assert evaluation._win_rate_tier(63) is None   # undefined gap in the source doc


def test_kd_tier_bands():
    assert evaluation._kd_tier(0.5) == "Poor"
    assert evaluation._kd_tier(0.95) == "Average"
    assert evaluation._kd_tier(1.10) == "Good"
    assert evaluation._kd_tier(1.20) == "Very Good"
    assert evaluation._kd_tier(1.35) == "Excellent"
    assert evaluation._kd_tier(0.85) is None  # undefined gap in the source doc, same pattern as win_rate


def test_normalize_kd_clamped_and_linear():
    assert evaluation._normalize_kd(0.8) == 0.0
    assert evaluation._normalize_kd(1.3) == 100.0
    assert evaluation._normalize_kd(1.05) == 50.0
    assert evaluation._normalize_kd(0.5) == 0.0   # clamped below 0.8
    assert evaluation._normalize_kd(2.0) == 100.0  # clamped above 1.3


ACE_ROW = {
    "operator": "Ace", "side": "Attacker", "kd": 1.15, "headshot_percent": 57.05,
    "kills": 645, "deaths": 563, "rounds_played": 849, "matches_played": 569,
    "first_bloods": 29, "first_deaths": 16, "clutches": 6, "clutches_lost": 25,
    "match_win_percent": 53.43,
}

SLEDGE_ROW = {
    "operator": "Sledge", "side": "Attacker", "kd": 1.09, "headshot_percent": 57.14,
    "kills": 49, "deaths": 45, "rounds_played": 58, "matches_played": 31,
    "first_bloods": 0, "first_deaths": 0, "clutches": 0, "clutches_lost": 0,
    "match_win_percent": 51.61,
}


def test_score_operator_all_components_included():
    result = evaluation.score_operator(ACE_ROW)
    assert result["excluded_components"] == []
    assert set(result["components"]) == {
        "win_rate", "entry_success_rate", "kd", "survival_rate", "clutch_rate", "headshot_percent",
    }
    assert result["components"]["win_rate"]["value"] == 53.43
    assert result["components"]["win_rate"]["tier"] == "Good"
    assert result["components"]["entry_success_rate"]["value"] == 64.44
    assert result["components"]["kd"]["value"] == 70.0
    assert result["components"]["kd"]["tier"] == "Very Good"
    assert result["components"]["survival_rate"]["value"] == 33.69
    assert result["components"]["clutch_rate"]["value"] == 19.35
    assert result["components"]["headshot_percent"]["value"] == 57.05
    assert result["total"] == 54.43


def test_score_operator_excludes_undefined_denominators():
    result = evaluation.score_operator(SLEDGE_ROW)
    assert set(result["excluded_components"]) == {"entry_success_rate", "clutch_rate"}
    assert "entry_success_rate" not in result["components"]
    assert "clutch_rate" not in result["components"]
    assert result["components"]["win_rate"]["tier"] == "Average"
    assert result["components"]["kd"]["tier"] == "Good"
    assert result["total"] == 50.25


MAVERICK_ROW = {
    "operator": "Maverick", "side": "Attacker", "kd": 0.64, "headshot_percent": 11.11,
    "kills": 9, "deaths": 14, "rounds_played": 19, "matches_played": 19,
    "first_bloods": 1, "first_deaths": 1, "clutches": 0, "clutches_lost": 1,
    "match_win_percent": 31.58,
}


def test_score_roster_filters_and_sorts():
    roster = evaluation.score_roster([ACE_ROW, SLEDGE_ROW, MAVERICK_ROW])
    assert [r["operator"] for r in roster] == ["Ace", "Sledge"]  # Maverick's 19 rounds < 20
    assert roster[0]["total"] == 54.43
    assert roster[1]["total"] == 50.25


def test_score_roster_custom_min_rounds_includes_maverick():
    roster = evaluation.score_roster([ACE_ROW, SLEDGE_ROW, MAVERICK_ROW], min_rounds=10)
    assert [r["operator"] for r in roster] == ["Ace", "Sledge", "Maverick"]
    assert roster[2]["total"] == 26.49


# Real GreasyJam fixture row: only 21 rounds played (13 matches), but a small-sample 69.23%
# win rate scores higher than operators with hundreds of rounds -- this is the exact case that
# motivated top_n (see docs/superpowers/plans/2026-07-03-player-evaluation-impact-score.md).
LOW_SAMPLE_HIGH_SCORE_ROW = {
    "operator": "Doc", "side": "Defender", "kd": 1.25, "headshot_percent": 66.67,
    "kills": 15, "deaths": 12, "rounds_played": 21, "matches_played": 13,
    "first_bloods": 0, "first_deaths": 0, "clutches": 0, "clutches_lost": 0,
    "match_win_percent": 69.23,
}


def test_score_roster_top_n_excludes_high_scoring_low_sample_operator():
    # Doc clears min_rounds (21 >= 20) and outscores both Ace and Sledge on total, but with
    # top_n=2 only the 2 most-played operators (by rounds_played) are considered -- Doc (21
    # rounds) loses out to Ace (849) and Sledge (58), regardless of his higher total.
    roster = evaluation.score_roster([ACE_ROW, SLEDGE_ROW, LOW_SAMPLE_HIGH_SCORE_ROW], top_n=2)
    assert [r["operator"] for r in roster] == ["Ace", "Sledge"]
    assert roster[0]["total"] == 54.43


def test_score_roster_default_top_n_is_10():
    assert evaluation.TOP_N_MOST_PLAYED == 10
    roster = evaluation.score_roster([ACE_ROW, SLEDGE_ROW, LOW_SAMPLE_HIGH_SCORE_ROW])
    assert [r["operator"] for r in roster] == ["Doc", "Ace", "Sledge"]


# Real GreasyJam fixture row: Thorn has a genuine, large (n=29) entry-attempt sample -- this
# proves the exclusion is side-based, not the existing zero-denominator case (SLEDGE_ROW above
# already covers that case).
THORN_ROW = {
    "operator": "Thorn", "side": "Defender", "kd": 1.63, "headshot_percent": 33.98,
    "kills": 206, "deaths": 126, "rounds_played": 245, "matches_played": 200,
    "first_bloods": 11, "first_deaths": 18, "clutches": 10, "clutches_lost": 14,
    "match_win_percent": 58.5,
}


def test_score_operator_excludes_entry_success_rate_for_defenders():
    result = evaluation.score_operator(THORN_ROW)
    assert "entry_success_rate" not in result["components"]
    assert "entry_success_rate" in result["excluded_components"]
    assert result["total"] == 61.26
