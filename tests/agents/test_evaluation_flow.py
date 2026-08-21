import json
import sys
from unittest.mock import patch

import siege_coach_backend.cli as cli
import siege_coach_backend.agents.evaluation_flow as evaluation_flow
import siege_coach_backend.agents.narration as narration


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
THORN_ROW = {
    "operator": "Thorn", "side": "Defender", "kd": 1.63, "headshot_percent": 33.98,
    "kills": 206, "deaths": 126, "rounds_played": 245, "matches_played": 200,
    "first_bloods": 11, "first_deaths": 18, "clutches": 10, "clutches_lost": 14,
    "match_win_percent": 58.5,
}
CASTLE_ROW = {
    "operator": "Castle", "side": "Defender", "kd": 0.75, "headshot_percent": 20.0,
    "kills": 30, "deaths": 40, "rounds_played": 70, "matches_played": 50,
    "first_bloods": 2, "first_deaths": 5, "clutches": 1, "clutches_lost": 5,
    "match_win_percent": 35.0,
}

FAKE_FETCH_RESULT = {
    "rows": [ACE_ROW, SLEDGE_ROW, MAVERICK_ROW, THORN_ROW, CASTLE_ROW],
    "cache_hit": True, "stale": False, "fetched_at": "2026-07-03T00:00:00", "error": None,
}
ATTACKER_ONLY_FETCH_RESULT = {
    "rows": [ACE_ROW, SLEDGE_ROW, MAVERICK_ROW],
    "cache_hit": True, "stale": False, "fetched_at": "2026-07-03T00:00:00", "error": None,
}
NO_ELIGIBLE_FETCH_RESULT = {
    "rows": [MAVERICK_ROW],
    "cache_hit": True, "stale": False, "fetched_at": "2026-07-03T00:00:00", "error": None,
}
FAKE_ROLES = {"Ace": {"name": "Ace", "roles": ["Front Line"], "side": "attacker"}}
FAKE_FETCH_RESULT_WITH_WARNING = {
    "rows": [ACE_ROW, SLEDGE_ROW, MAVERICK_ROW, THORN_ROW, CASTLE_ROW],
    "cache_hit": True, "stale": True, "fetched_at": "2026-07-03T00:00:00", "error": None,
    "warning": "Serving a cached result from 2026-07-03 -- the live API budget is exhausted.",
}


def test_answer_evaluation_single_named_operator():
    classification = {"usernames": ["GreasyJam"], "platform": "uplay",
                       "stat_type": "evaluation", "operator": "Ace"}
    with patch.object(evaluation_flow, "get_live_stats", return_value=FAKE_FETCH_RESULT), \
         patch.object(evaluation_flow, "_fetch_operator_roles", return_value=FAKE_ROLES), \
         patch.object(evaluation_flow, "get_coaching_signals", return_value=None), \
         patch.object(narration, "ask_model", return_value="You're solid on Ace, mainly from a strong win rate."):
        result = evaluation_flow.answer_evaluation("What's GreasyJam's Impact Score on Ace?", classification)

    assert result["error"] is None
    assert result["source"] == "live"
    assert result["scores"]["operator"] == "Ace"
    assert result["scores"]["total"] == 54.43
    assert result["scores"]["low_sample"] is False
    assert "Ace" in result["explanation"]


def _expected_roster_average(*rows):
    """Averages score_operator()'s own component values across the given rows -- the same
    computation _roster_average_components() should produce, kept independent of the
    implementation under test rather than importing it, so the test can't pass by
    tautology."""
    import siege_coach_backend.domain.impact_score as impact_score
    totals = {}
    for row in rows:
        for key, c in impact_score.score_operator(row)["components"].items():
            totals.setdefault(key, []).append(c["value"])
    return {key: round(sum(vals) / len(vals), 2) for key, vals in totals.items()}


def test_answer_evaluation_single_named_operator_includes_roster_average():
    # Issue #213: the radar's reference polygon needs a same-side roster baseline.
    # FAKE_FETCH_RESULT's attacker roster is [Ace, Sledge] -- Maverick (19 rounds) is
    # excluded by the sample-size gate, same as every other roster test in this file.
    classification = {"usernames": ["GreasyJam"], "platform": "uplay",
                       "stat_type": "evaluation", "operator": "Ace"}
    with patch.object(evaluation_flow, "get_live_stats", return_value=FAKE_FETCH_RESULT), \
         patch.object(evaluation_flow, "_fetch_operator_roles", return_value=FAKE_ROLES), \
         patch.object(evaluation_flow, "get_coaching_signals", return_value=None), \
         patch.object(narration, "ask_model", return_value="You're solid on Ace."):
        result = evaluation_flow.answer_evaluation("What's GreasyJam's Impact Score on Ace?", classification)

    assert result["scores"]["roster_average"] == _expected_roster_average(ACE_ROW, SLEDGE_ROW)


def test_answer_evaluation_side_specific_includes_roster_average():
    classification = {"usernames": ["GreasyJam"], "platform": "uplay",
                       "stat_type": "evaluation", "operator": None}
    with patch.object(evaluation_flow, "get_live_stats", return_value=FAKE_FETCH_RESULT), \
         patch.object(evaluation_flow, "_fetch_operator_roles", return_value=FAKE_ROLES), \
         patch.object(evaluation_flow, "get_coaching_signals", return_value=None), \
         patch.object(narration, "ask_model", return_value="Ace is your best attacker."):
        result = evaluation_flow.answer_evaluation("Who's GreasyJam's best attacker?", classification)

    assert result["scores"]["roster_average"] == _expected_roster_average(ACE_ROW, SLEDGE_ROW)


def test_answer_evaluation_roster_wide_includes_roster_average_per_side():
    classification = {"usernames": ["GreasyJam"], "platform": "uplay",
                       "stat_type": "evaluation", "operator": None}
    with patch.object(evaluation_flow, "get_live_stats", return_value=FAKE_FETCH_RESULT), \
         patch.object(evaluation_flow, "_fetch_operator_roles", return_value=FAKE_ROLES), \
         patch.object(evaluation_flow, "get_coaching_signals", return_value=None), \
         patch.object(narration, "ask_model", return_value="Ace leads on Attack, Thorn leads on Defense."):
        result = evaluation_flow.answer_evaluation("Which operator is GreasyJam best with?", classification)

    assert result["scores"]["attacker"]["roster_average"] == _expected_roster_average(ACE_ROW, SLEDGE_ROW)
    assert result["scores"]["defender"]["roster_average"] == _expected_roster_average(THORN_ROW, CASTLE_ROW)


def test_answer_evaluation_side_specific_includes_roster_ranking():
    # Issue #211: score_roster() computes a full ranking then discarded everything but the
    # pick -- the player couldn't see runners-up or margins. Same ranking every roster_average
    # test already relies on: attacker [Ace, Sledge] (Maverick excluded, 19 rounds).
    classification = {"usernames": ["GreasyJam"], "platform": "uplay",
                       "stat_type": "evaluation", "operator": None}
    with patch.object(evaluation_flow, "get_live_stats", return_value=FAKE_FETCH_RESULT), \
         patch.object(evaluation_flow, "_fetch_operator_roles", return_value=FAKE_ROLES), \
         patch.object(evaluation_flow, "get_coaching_signals", return_value=None), \
         patch.object(narration, "ask_model", return_value="Ace is your best attacker."):
        result = evaluation_flow.answer_evaluation("Who's GreasyJam's best attacker?", classification)

    assert result["scores"]["roster"] == [
        {"operator": "Ace", "total": 54.43}, {"operator": "Sledge", "total": 50.25},
    ]


def test_answer_evaluation_roster_wide_includes_roster_ranking_per_side():
    classification = {"usernames": ["GreasyJam"], "platform": "uplay",
                       "stat_type": "evaluation", "operator": None}
    with patch.object(evaluation_flow, "get_live_stats", return_value=FAKE_FETCH_RESULT), \
         patch.object(evaluation_flow, "_fetch_operator_roles", return_value=FAKE_ROLES), \
         patch.object(evaluation_flow, "get_coaching_signals", return_value=None), \
         patch.object(narration, "ask_model", return_value="Ace leads on Attack, Thorn leads on Defense."):
        result = evaluation_flow.answer_evaluation("Which operator is GreasyJam best with?", classification)

    assert result["scores"]["attacker"]["roster"] == [
        {"operator": "Ace", "total": 54.43}, {"operator": "Sledge", "total": 50.25},
    ]
    assert result["scores"]["defender"]["roster"] == [
        {"operator": "Thorn", "total": 61.26}, {"operator": "Castle", "total": 25.54},
    ]


def test_answer_evaluation_roster_ranking_caps_at_five():
    many_rows = [
        {"operator": f"Op{i}", "side": "Attacker", "kd": 1.0, "headshot_percent": 30.0,
         "kills": 100, "deaths": 100, "rounds_played": 100 - i, "matches_played": 50,
         "first_bloods": 10, "first_deaths": 5, "clutches": 2, "clutches_lost": 2,
         "match_win_percent": 50.0 + i}
        for i in range(8)
    ]
    fetch = {"rows": many_rows, "cache_hit": True, "stale": False,
              "fetched_at": "2026-07-03T00:00:00", "error": None}
    classification = {"usernames": ["GreasyJam"], "platform": "uplay",
                       "stat_type": "evaluation", "operator": None}
    with patch.object(evaluation_flow, "get_live_stats", return_value=fetch), \
         patch.object(evaluation_flow, "_fetch_operator_roles", return_value={}), \
         patch.object(evaluation_flow, "get_coaching_signals", return_value=None), \
         patch.object(narration, "ask_model", return_value="ok"):
        result = evaluation_flow.answer_evaluation("Who's GreasyJam's best attacker?", classification)

    assert len(result["scores"]["roster"]) == 5


def test_answer_evaluation_roster_average_absent_when_only_one_operator_qualifies():
    # A reference polygon coinciding with the picked operator's own polygon (average of just
    # itself) adds nothing -- omitted rather than rendered as a fake baseline.
    single_attacker = {
        "rows": [ACE_ROW, THORN_ROW, CASTLE_ROW],
        "cache_hit": True, "stale": False, "fetched_at": "2026-07-03T00:00:00", "error": None,
    }
    classification = {"usernames": ["GreasyJam"], "platform": "uplay",
                       "stat_type": "evaluation", "operator": "Ace"}
    with patch.object(evaluation_flow, "get_live_stats", return_value=single_attacker), \
         patch.object(evaluation_flow, "_fetch_operator_roles", return_value=FAKE_ROLES), \
         patch.object(evaluation_flow, "get_coaching_signals", return_value=None), \
         patch.object(narration, "ask_model", return_value="You're solid on Ace."):
        result = evaluation_flow.answer_evaluation("What's GreasyJam's Impact Score on Ace?", classification)

    assert result["scores"]["roster_average"] is None


def test_roster_average_components_none_below_two_entries():
    assert evaluation_flow._roster_average_components([]) is None
    assert evaluation_flow._roster_average_components(
        [{"components": {"kd": {"value": 50}}}]) is None


def test_roster_average_components_averages_each_component_independently():
    roster = [
        {"components": {"kd": {"value": 60}, "win_rate": {"value": 40}}},
        {"components": {"kd": {"value": 80}, "win_rate": {"value": 60}}},
    ]
    assert evaluation_flow._roster_average_components(roster) == {"kd": 70.0, "win_rate": 50.0}


def test_roster_average_components_only_averages_over_entries_that_have_the_component():
    # e.g. entry_success_rate excluded for a Defender roster entry with no entry attempts.
    roster = [
        {"components": {"kd": {"value": 60}, "clutch_rate": {"value": 100}}},
        {"components": {"kd": {"value": 80}}},
    ]
    assert evaluation_flow._roster_average_components(roster) == {"kd": 70.0, "clutch_rate": 100.0}


def test_answer_evaluation_named_operator_has_no_roster_ranking():
    # #211 is scoped to roster-wide questions ("who's my best operator") -- a targeted
    # named-operator lookup isn't asking for a ranking and shouldn't get an unsolicited one.
    classification = {"usernames": ["GreasyJam"], "platform": "uplay",
                       "stat_type": "evaluation", "operator": "Ace"}
    with patch.object(evaluation_flow, "get_live_stats", return_value=FAKE_FETCH_RESULT), \
         patch.object(evaluation_flow, "_fetch_operator_roles", return_value=FAKE_ROLES), \
         patch.object(evaluation_flow, "get_coaching_signals", return_value=None), \
         patch.object(narration, "ask_model", return_value="You're solid on Ace."):
        result = evaluation_flow.answer_evaluation("What's GreasyJam's Impact Score on Ace?", classification)

    assert "roster" not in result["scores"]


def test_answer_evaluation_roster_ranking_never_reaches_the_explanation_prompt():
    classification = {"usernames": ["GreasyJam"], "platform": "uplay",
                       "stat_type": "evaluation", "operator": None}
    captured = {}

    def fake_ask_model(prompt, **kwargs):
        captured["prompt"] = prompt
        return "Ace is your best attacker."

    with patch.object(evaluation_flow, "get_live_stats", return_value=FAKE_FETCH_RESULT), \
         patch.object(evaluation_flow, "_fetch_operator_roles", return_value=FAKE_ROLES), \
         patch.object(evaluation_flow, "get_coaching_signals", return_value=None), \
         patch.object(narration, "ask_model", side_effect=fake_ask_model):
        evaluation_flow.answer_evaluation("Who's GreasyJam's best attacker?", classification)

    assert '"roster"' not in captured["prompt"]


def test_answer_evaluation_roster_average_never_reaches_the_explanation_prompt():
    # roster_average is a frontend-only field -- it must not perturb narration, which has no
    # eval-case coverage for referencing a roster-average comparison.
    classification = {"usernames": ["GreasyJam"], "platform": "uplay",
                       "stat_type": "evaluation", "operator": "Ace"}
    captured = {}

    def fake_ask_model(prompt, **kwargs):
        captured["prompt"] = prompt
        return "You're solid on Ace."

    with patch.object(evaluation_flow, "get_live_stats", return_value=FAKE_FETCH_RESULT), \
         patch.object(evaluation_flow, "_fetch_operator_roles", return_value=FAKE_ROLES), \
         patch.object(evaluation_flow, "get_coaching_signals", return_value=None), \
         patch.object(narration, "ask_model", side_effect=fake_ask_model):
        evaluation_flow.answer_evaluation("What's GreasyJam's Impact Score on Ace?", classification)

    assert "roster_average" not in captured["prompt"]


def test_answer_evaluation_named_defender_operator_excludes_entry_success_rate():
    classification = {"usernames": ["GreasyJam"], "platform": "uplay",
                       "stat_type": "evaluation", "operator": "Thorn"}
    with patch.object(evaluation_flow, "get_live_stats", return_value=FAKE_FETCH_RESULT), \
         patch.object(evaluation_flow, "_fetch_operator_roles", return_value=FAKE_ROLES), \
         patch.object(evaluation_flow, "get_coaching_signals", return_value=None), \
         patch.object(narration, "ask_model", return_value="Thorn is a strong all-around defender."):
        result = evaluation_flow.answer_evaluation("What's GreasyJam's Impact Score on Thorn?", classification)

    assert result["scores"]["operator"] == "Thorn"
    assert result["scores"]["total"] == 61.26
    assert "entry_success_rate" not in result["scores"]["components"]
    assert "entry_success_rate" in result["scores"]["excluded_components"]


def test_answer_evaluation_roster_wide_best():
    classification = {"usernames": ["GreasyJam"], "platform": "uplay",
                       "stat_type": "evaluation", "operator": None}
    with patch.object(evaluation_flow, "get_live_stats", return_value=FAKE_FETCH_RESULT), \
         patch.object(evaluation_flow, "_fetch_operator_roles", return_value=FAKE_ROLES), \
         patch.object(evaluation_flow, "get_coaching_signals", return_value=None), \
         patch.object(narration, "ask_model", return_value="Ace leads on Attack, Thorn leads on Defense."):
        result = evaluation_flow.answer_evaluation("Which operator is GreasyJam best with?", classification)

    assert result["scores"]["attacker"]["operator"] == "Ace"
    assert result["scores"]["attacker"]["total"] == 54.43
    assert result["scores"]["defender"]["operator"] == "Thorn"
    assert result["scores"]["defender"]["total"] == 61.26


def test_answer_evaluation_roster_wide_weakness():
    classification = {"usernames": ["GreasyJam"], "platform": "uplay",
                       "stat_type": "evaluation", "operator": None}
    with patch.object(evaluation_flow, "get_live_stats", return_value=FAKE_FETCH_RESULT), \
         patch.object(evaluation_flow, "_fetch_operator_roles", return_value=FAKE_ROLES), \
         patch.object(evaluation_flow, "get_coaching_signals", return_value=None), \
         patch.object(narration, "ask_model", return_value="Sledge is weakest on Attack, Castle on Defense."):
        result = evaluation_flow.answer_evaluation("What's GreasyJam's biggest weakness?", classification)

    # Maverick (19 rounds) is excluded by the sample-size gate on both sides.
    assert result["scores"]["attacker"]["operator"] == "Sledge"
    assert result["scores"]["attacker"]["total"] == 50.25
    assert result["scores"]["defender"]["operator"] == "Castle"
    assert result["scores"]["defender"]["total"] == 25.54


def test_answer_evaluation_side_specific_attacker_question():
    classification = {"usernames": ["GreasyJam"], "platform": "uplay",
                       "stat_type": "evaluation", "operator": None}
    with patch.object(evaluation_flow, "get_live_stats", return_value=FAKE_FETCH_RESULT), \
         patch.object(evaluation_flow, "_fetch_operator_roles", return_value=FAKE_ROLES), \
         patch.object(evaluation_flow, "get_coaching_signals", return_value=None), \
         patch.object(narration, "ask_model", return_value="Ace is your best attacker."):
        result = evaluation_flow.answer_evaluation("Who's GreasyJam's best attacker?", classification)

    # Flat shape, same as a named-operator answer -- not the {"attacker", "defender"} shape.
    assert result["scores"]["operator"] == "Ace"
    assert result["scores"]["total"] == 54.43
    assert "attacker" not in result["scores"]
    assert "defender" not in result["scores"]


def test_answer_evaluation_side_specific_defender_weakness_question():
    classification = {"usernames": ["GreasyJam"], "platform": "uplay",
                       "stat_type": "evaluation", "operator": None}
    with patch.object(evaluation_flow, "get_live_stats", return_value=FAKE_FETCH_RESULT), \
         patch.object(evaluation_flow, "_fetch_operator_roles", return_value=FAKE_ROLES), \
         patch.object(evaluation_flow, "get_coaching_signals", return_value=None), \
         patch.object(narration, "ask_model", return_value="Castle is your weakest defender."):
        result = evaluation_flow.answer_evaluation("What's GreasyJam's weakest defender?", classification)

    assert result["scores"]["operator"] == "Castle"
    assert result["scores"]["total"] == 25.54


def test_answer_evaluation_side_specific_no_eligible_operators():
    classification = {"usernames": ["GreasyJam"], "platform": "uplay",
                       "stat_type": "evaluation", "operator": None}
    with patch.object(evaluation_flow, "get_live_stats", return_value=ATTACKER_ONLY_FETCH_RESULT), \
         patch.object(evaluation_flow, "_fetch_operator_roles", return_value=FAKE_ROLES), \
         patch.object(evaluation_flow, "get_coaching_signals", return_value=None):
        result = evaluation_flow.answer_evaluation("Who's GreasyJam's best defender?", classification)

    assert result["scores"] is None
    assert "Defender" in result["error"]


def test_answer_evaluation_roster_wide_one_side_missing():
    classification = {"usernames": ["GreasyJam"], "platform": "uplay",
                       "stat_type": "evaluation", "operator": None}
    with patch.object(evaluation_flow, "get_live_stats", return_value=ATTACKER_ONLY_FETCH_RESULT), \
         patch.object(evaluation_flow, "_fetch_operator_roles", return_value=FAKE_ROLES), \
         patch.object(evaluation_flow, "get_coaching_signals", return_value=None), \
         patch.object(narration, "ask_model", return_value="Ace is your best -- no defender data yet."):
        result = evaluation_flow.answer_evaluation("Which operator is GreasyJam best with?", classification)

    assert result["error"] is None
    assert result["scores"]["attacker"]["operator"] == "Ace"
    assert result["scores"]["defender"] is None


def test_answer_evaluation_roster_wide_neither_side_eligible():
    classification = {"usernames": ["GreasyJam"], "platform": "uplay",
                       "stat_type": "evaluation", "operator": None}
    with patch.object(evaluation_flow, "get_live_stats", return_value=NO_ELIGIBLE_FETCH_RESULT), \
         patch.object(evaluation_flow, "_fetch_operator_roles", return_value={}), \
         patch.object(evaluation_flow, "get_coaching_signals", return_value=None):
        result = evaluation_flow.answer_evaluation("Which operator is GreasyJam best with?", classification)

    assert result["scores"] is None
    assert "not enough rounds" in result["error"].lower()


def test_answer_evaluation_low_sample_flag():
    classification = {"usernames": ["GreasyJam"], "platform": "uplay",
                       "stat_type": "evaluation", "operator": "Maverick"}
    with patch.object(evaluation_flow, "get_live_stats", return_value=FAKE_FETCH_RESULT), \
         patch.object(evaluation_flow, "_fetch_operator_roles", return_value=FAKE_ROLES), \
         patch.object(evaluation_flow, "get_coaching_signals", return_value=None), \
         patch.object(narration, "ask_model", return_value="Small sample, but here's Maverick."):
        result = evaluation_flow.answer_evaluation("What's GreasyJam's Impact Score on Maverick?", classification)

    assert result["scores"]["operator"] == "Maverick"
    assert result["scores"]["total"] == 26.49
    assert result["scores"]["low_sample"] is True


def test_answer_evaluation_no_identity_asks_clarifying_question():
    classification = {"usernames": [], "platform": None, "stat_type": "evaluation", "operator": None}
    result = evaluation_flow.answer_evaluation("What's my Impact Score?", classification)

    assert result["scores"] is None
    assert "gamertag" in result["error"].lower()


def test_answer_evaluation_operator_not_found():
    classification = {"usernames": ["GreasyJam"], "platform": "uplay",
                       "stat_type": "evaluation", "operator": "Rook"}
    with patch.object(evaluation_flow, "get_live_stats", return_value=FAKE_FETCH_RESULT), \
         patch.object(evaluation_flow, "_fetch_operator_roles", return_value=FAKE_ROLES), \
         patch.object(evaluation_flow, "get_coaching_signals", return_value=None):
        result = evaluation_flow.answer_evaluation("What's GreasyJam's Impact Score on Rook?", classification)

    assert result["scores"] is None
    assert "Rook" in result["error"]


def test_answer_evaluation_explanation_failure_falls_back_gracefully():
    classification = {"usernames": ["GreasyJam"], "platform": "uplay",
                       "stat_type": "evaluation", "operator": "Ace"}
    with patch.object(evaluation_flow, "get_live_stats", return_value=FAKE_FETCH_RESULT), \
         patch.object(evaluation_flow, "_fetch_operator_roles", return_value=FAKE_ROLES), \
         patch.object(evaluation_flow, "get_coaching_signals", return_value=None), \
         patch.object(narration, "ask_model", side_effect=RuntimeError("API down")):
        result = evaluation_flow.answer_evaluation("What's GreasyJam's Impact Score on Ace?", classification)

    assert result["scores"]["total"] == 54.43
    assert result["explanation"] is None
    assert result["error"] is None


def test_run_explanation_model_uses_prose_temperature():
    """All three explanation prompts flow through run_explanation_model -- it must pass
    temperature=1.0 so explanations keep their pre-hardening sampling behavior."""
    with patch.object(narration, "ask_model", return_value="Solid performance.") as mock_ask:
        evaluation_flow.run_explanation_model("some prompt", "some system prompt")
    assert mock_ask.call_args.kwargs.get("temperature") == 1.0


def test_fetch_operator_roles_db_failure_returns_empty_dict():
    with patch.object(evaluation_flow, "get_conn", side_effect=Exception("DB down")):
        result = evaluation_flow._fetch_operator_roles(["Ace"])

    assert result == {}


def test_answer_evaluation_explanation_with_forbidden_term_is_discarded():
    classification = {"usernames": ["GreasyJam"], "platform": "uplay",
                       "stat_type": "evaluation", "operator": "Ace"}
    with patch.object(evaluation_flow, "get_live_stats", return_value=FAKE_FETCH_RESULT), \
         patch.object(evaluation_flow, "_fetch_operator_roles", return_value=FAKE_ROLES), \
         patch.object(evaluation_flow, "get_coaching_signals", return_value=None), \
         patch.object(narration, "ask_model",
                       return_value="Your KOST is great and your win rate is solid."):
        result = evaluation_flow.answer_evaluation("What's GreasyJam's Impact Score on Ace?", classification)

    assert result["explanation"] is None
    assert result["scores"]["operator"] == "Ace"
    assert result["scores"]["total"] == 54.43


FLAT_EVALUATION_ANSWER = {
    "scores": {"operator": "Ace", "total": 54.43, "low_sample": False,
               "components": {}, "excluded_components": []},
    "explanation": "You're solid on Ace, mainly from a strong win rate.",
    "error": None, "retries": 0, "source": "live",
    "live_meta": {"usernames": ["GreasyJam"], "platform": "uplay",
                  "stat_type": "evaluation", "cache_hit": True, "stale": False,
                  "fetched_at": "2026-07-03T00:00:00", "platform_assumed": False},
}
NESTED_EVALUATION_ANSWER = {
    "scores": {
        "attacker": {"operator": "Ace", "total": 54.43, "low_sample": False,
                      "components": {}, "excluded_components": []},
        "defender": {"operator": "Thorn", "total": 61.26, "low_sample": False,
                      "components": {}, "excluded_components": []},
    },
    "explanation": "Ace leads on Attack, Thorn leads on Defense.",
    "error": None, "retries": 0, "source": "live",
    "live_meta": {"usernames": ["GreasyJam"], "platform": "uplay",
                  "stat_type": "evaluation", "cache_hit": True, "stale": False,
                  "fetched_at": "2026-07-03T00:00:00", "platform_assumed": False},
}


def test_main_prints_flat_evaluation_answer_without_crashing(capsys, monkeypatch):
    """Regression test: main() used to assume every non-error result has a "rows" key,
    but answer_evaluation() results never have one -- this crashed with KeyError('rows')
    on every successful Impact Score answer."""
    monkeypatch.setattr(sys, "argv", ["cli.py", "What's", "GreasyJam's", "Impact", "Score", "on", "Ace?"])
    with patch.object(cli, "answer", return_value=FLAT_EVALUATION_ANSWER):
        cli.main()

    out = capsys.readouterr().out
    assert "Ace" in out
    assert "54.43" in out


def test_main_prints_nested_evaluation_answer_without_crashing(capsys, monkeypatch):
    """Same regression, but for the roster-wide {"attacker", "defender"} scores shape."""
    monkeypatch.setattr(sys, "argv", ["cli.py", "Which", "operator", "is", "GreasyJam", "best", "with?"])
    with patch.object(cli, "answer", return_value=NESTED_EVALUATION_ANSWER):
        cli.main()

    out = capsys.readouterr().out
    assert "Ace" in out
    assert "Thorn" in out


def test_answer_evaluation_includes_coaching_signals_in_single_operator_explanation():
    classification = {"usernames": ["GreasyJam"], "platform": "uplay",
                       "stat_type": "evaluation", "operator": "Ace"}
    coaching_signals = {
        "total_rounds": 12,
        "shot_accuracy": {"Attacker": {"average": 20.0, "trend": "improving", "rounds": 6}},
        "first_shooter_win_rate": None,
        "weakest_map": {"map": "Bank", "accuracy": 10.0, "rounds": 3},
    }
    captured = {}

    def fake_ask_model(prompt, system, temperature=None):
        captured["prompt"] = prompt
        return "You're improving on Attack, especially on Bank."

    with patch.object(evaluation_flow, "get_live_stats", return_value=FAKE_FETCH_RESULT), \
         patch.object(evaluation_flow, "_fetch_operator_roles", return_value=FAKE_ROLES), \
         patch.object(evaluation_flow, "get_coaching_signals", return_value=coaching_signals), \
         patch.object(narration, "ask_model", side_effect=fake_ask_model):
        result = evaluation_flow.answer_evaluation("What's GreasyJam's Impact Score on Ace?", classification)

    assert result["explanation"] == "You're improving on Attack, especially on Bank."
    assert "coaching signals" in captured["prompt"].lower()
    assert "\"trend\": \"improving\"" in captured["prompt"]


def test_evaluation_explanation_prompts_mention_positioning_approach():
    # Both system prompts' coaching-signals parenthetical must mention the new signal so the
    # LLM knows it's allowed to reference it -- a documentation-only regression guard (issue #68).
    assert "holding an angle" in evaluation_flow.EVALUATION_EXPLANATION_SYSTEM_PROMPT
    assert "holding an angle" in evaluation_flow.ROSTER_EVALUATION_EXPLANATION_SYSTEM_PROMPT


def test_answer_evaluation_includes_coaching_signals_in_roster_explanation():
    classification = {"usernames": ["GreasyJam"], "platform": "uplay",
                       "stat_type": "evaluation", "operator": None}
    coaching_signals = {
        "total_rounds": 10,
        "shot_accuracy": {"Defender": {"average": 50.0, "trend": "stable", "rounds": 4}},
        "first_shooter_win_rate": {
            "first_shooter": {"win_rate": 80.0, "engagements": 5},
            "not_first_shooter": {"win_rate": 20.0, "engagements": 5},
        },
        "weakest_map": None,
    }
    captured = {}

    def fake_ask_model(prompt, system, temperature=None):
        captured["prompt"] = prompt
        # Names both operators so the name-mention guard (see
        # test_explain_roster_evaluation_* below) stays inert -- this test is about the
        # coaching-signals prompt content, not the naming guard.
        return "You win far more often when you shoot first, whether on Ace or Thorn."

    with patch.object(evaluation_flow, "get_live_stats", return_value=FAKE_FETCH_RESULT), \
         patch.object(evaluation_flow, "_fetch_operator_roles", return_value=FAKE_ROLES), \
         patch.object(evaluation_flow, "get_coaching_signals", return_value=coaching_signals), \
         patch.object(narration, "ask_model", side_effect=fake_ask_model):
        result = evaluation_flow.answer_evaluation("What have I been doing wrong?", classification)

    assert result["explanation"] == "You win far more often when you shoot first, whether on Ace or Thorn."
    assert "first_shooter" in captured["prompt"]
    assert "80.0" in captured["prompt"]


ROSTER_SCORES_BOTH_SIDES = {
    "attacker": {"operator": "Ace", "side": "Attacker", "total": 54.43,
                 "components": {}, "excluded_components": []},
    "defender": {"operator": "Thorn", "side": "Defender", "total": 61.26,
                 "components": {}, "excluded_components": []},
}


def test_explain_roster_evaluation_no_retry_when_both_names_present():
    """Guard is inert when the model already names both operators -- exactly one ask_model call."""
    calls = []

    def fake_ask_model(prompt, system, temperature=None):
        calls.append(prompt)
        return "Ace leads on Attack, Thorn leads on Defense."

    with patch.object(narration, "ask_model", side_effect=fake_ask_model):
        explanation = evaluation_flow._explain_roster_evaluation(
            "Which operator is GreasyJam best with?", ROSTER_SCORES_BOTH_SIDES, {})

    assert len(calls) == 1
    assert explanation == "Ace leads on Attack, Thorn leads on Defense."


def test_explain_roster_evaluation_retries_when_operator_name_missing():
    """Reproduces the live_weakness_greasyjam flake: the first explanation omits one of the two
    operators. The guard should retry once with an explicit reminder, and use the retried
    explanation once it names both."""
    calls = []

    def fake_ask_model(prompt, system, temperature=None):
        calls.append(prompt)
        if len(calls) == 1:
            return "Ace is struggling badly on Attack with a low entry success rate."
        return "Ace struggles on Attack, while Thorn is a much stronger defender by comparison."

    with patch.object(narration, "ask_model", side_effect=fake_ask_model):
        explanation = evaluation_flow._explain_roster_evaluation(
            "What's GreasyJam's biggest weakness?", ROSTER_SCORES_BOTH_SIDES, {})

    assert len(calls) == 2
    assert "Ace" in explanation
    assert "Thorn" in explanation
    # The retry prompt should explicitly call out what was missing so it isn't just prompt luck.
    assert "Thorn" in calls[1]


def test_explain_roster_evaluation_falls_back_when_retry_still_missing_name():
    """If even the retry omits an operator, a deterministic addendum guarantees both operators
    are named rather than shipping an explanation that silently drops one -- and the retry loop
    must terminate (exactly one retry, never an infinite loop)."""
    calls = []

    def fake_ask_model(prompt, system, temperature=None):
        calls.append(prompt)
        return "Ace is struggling badly on Attack with a low entry success rate."

    with patch.object(narration, "ask_model", side_effect=fake_ask_model):
        explanation = evaluation_flow._explain_roster_evaluation(
            "What's GreasyJam's biggest weakness?", ROSTER_SCORES_BOTH_SIDES, {})

    assert len(calls) == 2
    assert "Ace" in explanation
    assert "Thorn" in explanation


def test_explain_roster_evaluation_single_side_skips_name_guard():
    """Only one side present (the other has no eligible operator yet) -- nothing to guard
    against, so no retry should be attempted even if the lone operator's name is unmentioned."""
    scores = {"attacker": ROSTER_SCORES_BOTH_SIDES["attacker"], "defender": None}
    calls = []

    def fake_ask_model(prompt, system, temperature=None):
        calls.append(prompt)
        return "Solid performance overall, no real weaknesses yet."

    with patch.object(narration, "ask_model", side_effect=fake_ask_model):
        explanation = evaluation_flow._explain_roster_evaluation("q", scores, {})

    assert len(calls) == 1
    assert explanation == "Solid performance overall, no real weaknesses yet."


def test_answer_evaluation_single_operator_propagates_warning():
    """Issue #114 follow-up: get_live_stats()'s "warning" (e.g. a stale-cache serve) must
    reach the final result dict, not just "error" -- a score built on stale data with total
    confidence and zero indication to the user is the exact bug this guards against."""
    classification = {"usernames": ["GreasyJam"], "platform": "uplay",
                       "stat_type": "evaluation", "operator": "Ace"}
    with patch.object(evaluation_flow, "get_live_stats", return_value=FAKE_FETCH_RESULT_WITH_WARNING), \
         patch.object(evaluation_flow, "_fetch_operator_roles", return_value=FAKE_ROLES), \
         patch.object(evaluation_flow, "get_coaching_signals", return_value=None), \
         patch.object(narration, "ask_model", return_value="You're solid on Ace, mainly from a strong win rate."):
        result = evaluation_flow.answer_evaluation("What's GreasyJam's Impact Score on Ace?", classification)

    assert result["error"] is None
    assert result["warning"] == FAKE_FETCH_RESULT_WITH_WARNING["warning"]
    assert result["scores"]["operator"] == "Ace"


def test_answer_evaluation_roster_wide_propagates_warning():
    """Same as above, but for the roster-wide {"attacker", "defender"} scores shape."""
    classification = {"usernames": ["GreasyJam"], "platform": "uplay",
                       "stat_type": "evaluation", "operator": None}
    with patch.object(evaluation_flow, "get_live_stats", return_value=FAKE_FETCH_RESULT_WITH_WARNING), \
         patch.object(evaluation_flow, "_fetch_operator_roles", return_value=FAKE_ROLES), \
         patch.object(evaluation_flow, "get_coaching_signals", return_value=None), \
         patch.object(narration, "ask_model", return_value="Ace leads on Attack, Thorn leads on Defense."):
        result = evaluation_flow.answer_evaluation("Which operator is GreasyJam best with?", classification)

    assert result["error"] is None
    assert result["warning"] == FAKE_FETCH_RESULT_WITH_WARNING["warning"]
    assert result["scores"]["attacker"]["operator"] == "Ace"


def test_answer_evaluation_omits_coaching_signals_section_when_none():
    classification = {"usernames": ["GreasyJam"], "platform": "uplay",
                       "stat_type": "evaluation", "operator": "Ace"}
    captured = {}

    def fake_ask_model(prompt, system, temperature=None):
        captured["prompt"] = prompt
        return "You're solid on Ace, mainly from a strong win rate."

    with patch.object(evaluation_flow, "get_live_stats", return_value=FAKE_FETCH_RESULT), \
         patch.object(evaluation_flow, "_fetch_operator_roles", return_value=FAKE_ROLES), \
         patch.object(evaluation_flow, "get_coaching_signals", return_value=None), \
         patch.object(narration, "ask_model", side_effect=fake_ask_model):
        evaluation_flow.answer_evaluation("What's GreasyJam's Impact Score on Ace?", classification)

    assert "coaching signals" not in captured["prompt"].lower()


# --- best vs weakest comes from the classifier, not three substrings (issue #269) ---

def test_wants_weakest_operator_trusts_the_classifier_over_the_wording():
    """"what am i bad at" carries none of the keywords but means the weakest operator."""
    assert evaluation_flow._wants_weakest_operator("what am i bad at", "weakest") is True
    assert evaluation_flow._wants_weakest_operator("which op is holding me back", "weakest") is True


def test_wants_weakest_operator_classifier_best_overrides_a_keyword_hit():
    """"my worst map is Border, so who should I main there" is a best question."""
    assert evaluation_flow._wants_weakest_operator("my worst map, who should i main", "best") is False


def test_wants_weakest_operator_falls_back_to_keywords_without_a_classification():
    assert evaluation_flow._wants_weakest_operator("whats my weakest operator", None) is True
    assert evaluation_flow._wants_weakest_operator("whos my best operator", None) is False


def test_wants_weakest_operator_ignores_an_unrecognized_polarity():
    assert evaluation_flow._wants_weakest_operator("whats my weakest operator", "sideways") is True


def _roster(*pairs):
    return [{"operator": op, "total": t} for op, t in pairs]


def test_roster_ranking_shows_the_top_for_a_best_question():
    roster = _roster(("Brava", 55.13), ("Ace", 54.08), ("Dokkaebi", 49.89), ("Buck", 47.79),
                     ("Osa", 47.13), ("Deimos", 36.08))
    ranked = evaluation_flow._roster_ranking(roster, weakest=False)
    assert [r["operator"] for r in ranked] == ["Brava", "Ace", "Dokkaebi", "Buck", "Osa"]


def test_roster_ranking_shows_the_bottom_for_a_weakest_question():
    """The named operator must appear in the ranking beside the prose that names them."""
    roster = _roster(("Brava", 55.13), ("Ace", 54.08), ("Dokkaebi", 49.89), ("Buck", 47.79),
                     ("Osa", 47.13), ("Deimos", 36.08))
    ranked = evaluation_flow._roster_ranking(roster, weakest=True)
    assert [r["operator"] for r in ranked] == ["Deimos", "Osa", "Buck", "Dokkaebi", "Ace"]
    assert ranked[0]["total"] == 36.08


def test_roster_ranking_below_the_cap_keeps_every_operator_either_way():
    roster = _roster(("Brava", 55.13), ("Deimos", 36.08))
    assert [r["operator"] for r in evaluation_flow._roster_ranking(roster, weakest=False)] == \
        ["Brava", "Deimos"]
    assert [r["operator"] for r in evaluation_flow._roster_ranking(roster, weakest=True)] == \
        ["Deimos", "Brava"]


# --- radar axes are scaled against the player's own roster (issue #287) ---

def _scored(op, **components):
    return {"operator": op, "total": 50.0,
            "components": {k: {"value": v, "weight": 10, "tier": None}
                           for k, v in components.items()}}


def test_roster_ranges_span_every_component_across_the_roster():
    roster = [_scored("Brava", win_rate=58.18, kd=100.0),
              _scored("Ace", win_rate=54.0, kd=60.0),
              _scored("Osa", win_rate=47.13, kd=20.0)]
    ranges = evaluation_flow._roster_component_ranges(roster)
    assert ranges == {"win_rate": {"min": 47.13, "max": 58.18},
                      "kd": {"min": 20.0, "max": 100.0}}


def test_roster_ranges_need_two_operators_like_the_average_does():
    assert evaluation_flow._roster_component_ranges([_scored("Brava", win_rate=58.18)]) is None
    assert evaluation_flow._roster_component_ranges([]) is None


def test_roster_ranges_cover_a_component_only_some_operators_have():
    """clutch_rate is excluded for an operator with no clutch situations recorded."""
    roster = [_scored("Brava", win_rate=58.18, clutch_rate=30.0),
              _scored("Ace", win_rate=54.0)]
    ranges = evaluation_flow._roster_component_ranges(roster)
    assert ranges["clutch_rate"] == {"min": 30.0, "max": 30.0}
