import json
from unittest.mock import patch

import agent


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
MAVERICK_ROW = {
    "operator": "Maverick", "side": "Attacker", "kd": 0.64, "headshot_percent": 11.11,
    "kills": 9, "deaths": 14, "rounds_played": 19, "matches_played": 19,
    "first_bloods": 1, "first_deaths": 1, "clutches": 0, "clutches_lost": 1,
    "match_win_percent": 31.58,
}

FAKE_FETCH_RESULT = {
    "rows": [ACE_ROW, SLEDGE_ROW, MAVERICK_ROW],
    "cache_hit": True, "stale": False, "fetched_at": "2026-07-03T00:00:00", "error": None,
}
FAKE_ROLES = {"Ace": {"name": "Ace", "roles": ["Front Line"], "side": "attacker"}}


def test_answer_evaluation_single_named_operator():
    classification = {"usernames": ["GreasyJam"], "platform": "uplay",
                       "stat_type": "evaluation", "operator": "Ace"}
    with patch.object(agent, "get_live_stats", return_value=FAKE_FETCH_RESULT), \
         patch.object(agent, "_fetch_operator_roles", return_value=FAKE_ROLES), \
         patch.object(agent, "ask_model", return_value="You're solid on Ace, mainly from a strong win rate."):
        result = agent.answer_evaluation("What's GreasyJam's Impact Score on Ace?", classification)

    assert result["error"] is None
    assert result["source"] == "live"
    assert result["scores"]["operator"] == "Ace"
    assert result["scores"]["total"] == 54.43
    assert result["scores"]["low_sample"] is False
    assert "Ace" in result["explanation"]


def test_answer_evaluation_roster_wide_weakness():
    classification = {"usernames": ["GreasyJam"], "platform": "uplay",
                       "stat_type": "evaluation", "operator": None}
    with patch.object(agent, "get_live_stats", return_value=FAKE_FETCH_RESULT), \
         patch.object(agent, "_fetch_operator_roles", return_value=FAKE_ROLES), \
         patch.object(agent, "ask_model", return_value="Sledge is your weakest by score."):
        result = agent.answer_evaluation("What's GreasyJam's biggest weakness?", classification)

    # Maverick (19 rounds) is excluded by the sample-size gate; between Ace (54.43) and
    # Sledge (50.25), Sledge is weakest.
    assert result["scores"]["operator"] == "Sledge"
    assert result["scores"]["total"] == 50.25


def test_answer_evaluation_roster_wide_best():
    classification = {"usernames": ["GreasyJam"], "platform": "uplay",
                       "stat_type": "evaluation", "operator": None}
    with patch.object(agent, "get_live_stats", return_value=FAKE_FETCH_RESULT), \
         patch.object(agent, "_fetch_operator_roles", return_value=FAKE_ROLES), \
         patch.object(agent, "ask_model", return_value="Ace is your best by score."):
        result = agent.answer_evaluation("Which operator is GreasyJam best with?", classification)

    assert result["scores"]["operator"] == "Ace"
    assert result["scores"]["total"] == 54.43


def test_answer_evaluation_low_sample_flag():
    classification = {"usernames": ["GreasyJam"], "platform": "uplay",
                       "stat_type": "evaluation", "operator": "Maverick"}
    with patch.object(agent, "get_live_stats", return_value=FAKE_FETCH_RESULT), \
         patch.object(agent, "_fetch_operator_roles", return_value=FAKE_ROLES), \
         patch.object(agent, "ask_model", return_value="Small sample, but here's Maverick."):
        result = agent.answer_evaluation("What's GreasyJam's Impact Score on Maverick?", classification)

    assert result["scores"]["operator"] == "Maverick"
    assert result["scores"]["total"] == 26.49
    assert result["scores"]["low_sample"] is True


def test_answer_evaluation_no_identity_asks_clarifying_question():
    classification = {"usernames": [], "platform": None, "stat_type": "evaluation", "operator": None}
    result = agent.answer_evaluation("What's my Impact Score?", classification)

    assert result["scores"] is None
    assert "gamertag" in result["error"].lower()


def test_answer_evaluation_operator_not_found():
    classification = {"usernames": ["GreasyJam"], "platform": "uplay",
                       "stat_type": "evaluation", "operator": "Rook"}
    with patch.object(agent, "get_live_stats", return_value=FAKE_FETCH_RESULT), \
         patch.object(agent, "_fetch_operator_roles", return_value=FAKE_ROLES):
        result = agent.answer_evaluation("What's GreasyJam's Impact Score on Rook?", classification)

    assert result["scores"] is None
    assert "Rook" in result["error"]


def test_answer_evaluation_explanation_failure_falls_back_gracefully():
    classification = {"usernames": ["GreasyJam"], "platform": "uplay",
                       "stat_type": "evaluation", "operator": "Ace"}
    with patch.object(agent, "get_live_stats", return_value=FAKE_FETCH_RESULT), \
         patch.object(agent, "_fetch_operator_roles", return_value=FAKE_ROLES), \
         patch.object(agent, "ask_model", side_effect=RuntimeError("API down")):
        result = agent.answer_evaluation("What's GreasyJam's Impact Score on Ace?", classification)

    assert result["scores"]["total"] == 54.43
    assert result["explanation"] is None
    assert result["error"] is None


def test_fetch_operator_roles_db_failure_returns_empty_dict():
    with patch.object(agent, "get_conn", side_effect=Exception("DB down")):
        result = agent._fetch_operator_roles(["Ace"])

    assert result == {}


def test_answer_evaluation_explanation_with_forbidden_term_is_discarded():
    classification = {"usernames": ["GreasyJam"], "platform": "uplay",
                       "stat_type": "evaluation", "operator": "Ace"}
    with patch.object(agent, "get_live_stats", return_value=FAKE_FETCH_RESULT), \
         patch.object(agent, "_fetch_operator_roles", return_value=FAKE_ROLES), \
         patch.object(agent, "ask_model",
                       return_value="Your KOST is great and your win rate is solid."):
        result = agent.answer_evaluation("What's GreasyJam's Impact Score on Ace?", classification)

    assert result["explanation"] is None
    assert result["scores"]["operator"] == "Ace"
    assert result["scores"]["total"] == 54.43
