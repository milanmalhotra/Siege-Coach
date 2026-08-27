from unittest.mock import patch

import siege_coach_backend.dispatch as dispatch
import siege_coach_backend.agents.coaching_signal as coaching_signal
import siege_coach_backend.agents.narration as narration

SIGNALS = {
    "total_rounds": 40,
    "shot_accuracy": {
        "Attacker": {"average": 28.4, "trend": "improving", "rounds": 20},
        "Defender": {"average": 35.1, "trend": "stable", "rounds": 20},
    },
    "weakest_map": {"map": "Kafe Dostoyevsky", "accuracy": 41.2, "rounds": 4},
    "map_accuracy": [
        {"map": "Kafe Dostoyevsky", "accuracy": 41.2, "rounds": 4},
        {"map": "Bank", "accuracy": 55.0, "rounds": 6},
    ],
    "first_shooter_win_rate": {
        "first_shooter": {"win_rate": 84.14, "engagements": 145},
        "not_first_shooter": {"win_rate": 20.16, "engagements": 124},
    },
    "positioning_approach": {
        "holding": {"win_rate": 47.62, "engagements": 21},
        "swinging": {"win_rate": 52.94, "engagements": 51},
    },
    "recoil_control": {
        "rounds": 24, "bursts": 96, "ray_coverage_pct": 90.0,
        "by_side": {
            "Defender": {"avg_vertical_drift_deg": 5.0, "avg_spread_deg": 1.5,
                         "median_first_pitch_deg": -6.0, "tap_ratio": 0.25, "rounds": 8,
                         "trend": "stable"},
            "Attacker": {"avg_vertical_drift_deg": 5.0, "avg_spread_deg": 1.5,
                         "median_first_pitch_deg": -6.0, "tap_ratio": 0.25, "rounds": 16,
                         "trend": "improving"},
        },
        "recent_vs_baseline": {"vertical_drift_delta_deg": -2.2, "matches_recent": 3},
        "spray": {"min_shots": 3, "weapons": [
            {"weapon": "PDW9", "bursts": 46, "shown": 40,
             "avg_abs_vertical_drift_deg": 2.75, "avg_spread_deg": 2.36, "kill_bursts": 6,
             "paths": [[[0.0, 0.0], [0.3, 1.1], [0.5, 2.4]]] * 40,
             "kills": [1] * 6 + [0] * 34},
        ]},
    },
}


def _classification(stat_type, usernames=("GreasyJam",)):
    return {"intent": "live_player", "usernames": list(usernames), "platform": None,
            "stat_type": stat_type, "operator": None, "playlist": None,
            "match_count": None, "mode": None}


def test_answer_coaching_signal_weakest_map():
    # Issue #206: rows carry every qualifying map (map_accuracy), not just the single
    # worst one -- "Kafe, 41.2%" alone gave no sense of scale against the player's other maps.
    with patch.object(coaching_signal, "get_coaching_signals", return_value=SIGNALS) as mock_fn:
        result = coaching_signal.answer_coaching_signal(
            "Which map is GreasyJam weakest on?", _classification("weakest_map"))

    assert result["error"] is None
    assert result["source"] == "replay_coaching_signal"
    assert result["rows"] == [
        {"map": "Kafe Dostoyevsky", "accuracy": 41.2, "rounds": 4},
        {"map": "Bank", "accuracy": 55.0, "rounds": 6},
    ]
    mock_fn.assert_called_once_with("GreasyJam")


def test_answer_coaching_signal_weakest_map_no_data_when_map_accuracy_is_empty():
    # map_accuracy can be [] (no map meets the per-map minimum) even when other signals are
    # present -- must be treated as "no data", not an empty rows success.
    signals_no_maps = {**SIGNALS, "weakest_map": None, "map_accuracy": []}
    with patch.object(coaching_signal, "get_coaching_signals", return_value=signals_no_maps):
        result = coaching_signal.answer_coaching_signal(
            "Which map is GreasyJam weakest on?", _classification("weakest_map"))

    assert result["rows"] == []
    assert result["error"] is not None


def test_answer_coaching_signal_accuracy_trend_one_row_per_side_in_canonical_order():
    with patch.object(coaching_signal, "get_coaching_signals", return_value=SIGNALS):
        result = coaching_signal.answer_coaching_signal(
            "Is GreasyJam's aim improving?", _classification("accuracy_trend"))

    assert result["error"] is None
    assert result["rows"] == [
        {"side": "Attacker", "accuracy": 28.4, "trend": "improving", "rounds": 20},
        {"side": "Defender", "accuracy": 35.1, "trend": "stable", "rounds": 20},
    ]


def test_answer_coaching_signal_accuracy_trend_only_present_sides():
    one_side = {**SIGNALS, "shot_accuracy": {
        "Defender": {"average": 35.1, "trend": "stable", "rounds": 20},
    }}
    with patch.object(coaching_signal, "get_coaching_signals", return_value=one_side):
        result = coaching_signal.answer_coaching_signal(
            "Is GreasyJam's aim improving?", _classification("accuracy_trend"))

    assert result["rows"] == [{"side": "Defender", "accuracy": 35.1, "trend": "stable", "rounds": 20}]


def test_answer_coaching_signal_accuracy_trend_no_data_when_shot_accuracy_empty():
    no_accuracy = {**SIGNALS, "shot_accuracy": {}}
    with patch.object(coaching_signal, "get_coaching_signals", return_value=no_accuracy):
        result = coaching_signal.answer_coaching_signal(
            "Is GreasyJam's aim improving?", _classification("accuracy_trend"))

    assert result["rows"] == []
    assert result["error"] is not None


def test_answer_coaching_signal_first_shooter_win_rate_flattens_nested_shape():
    with patch.object(coaching_signal, "get_coaching_signals", return_value=SIGNALS):
        result = coaching_signal.answer_coaching_signal(
            "Why does GreasyJam lose 1v1 gunfights?", _classification("first_shooter_win_rate"))

    assert result["error"] is None
    assert result["rows"] == [{
        "shot_first_win_rate": 84.14, "shot_first_engagements": 145,
        "not_shot_first_win_rate": 20.16, "not_shot_first_engagements": 124,
    }]


def test_answer_coaching_signal_positioning_approach_flattens_nested_shape():
    with patch.object(coaching_signal, "get_coaching_signals", return_value=SIGNALS):
        result = coaching_signal.answer_coaching_signal(
            "Should GreasyJam hold angles or swing more?", _classification("positioning_approach"))

    assert result["error"] is None
    assert result["rows"] == [{
        "holding_win_rate": 47.62, "holding_engagements": 21,
        "swinging_win_rate": 52.94, "swinging_engagements": 51,
    }]


def test_answer_coaching_signal_recoil_control_one_row_per_side_in_canonical_order():
    with patch.object(coaching_signal, "get_coaching_signals", return_value=SIGNALS):
        result = coaching_signal.answer_coaching_signal(
            "How is GreasyJam's recoil control?", _classification("recoil_control"))
    assert result["error"] is None
    assert [r["side"] for r in result["rows"]] == ["Attacker", "Defender"]
    assert result["rows"][0] == {
        "side": "Attacker", "avg_vertical_drift_deg": 5.0, "avg_spread_deg": 1.5,
        "median_first_pitch_deg": -6.0, "tap_ratio": 0.25, "rounds": 16,
        "trend": "improving", "ray_coverage_pct": 90.0,
    }
    assert "degrees" in result["narration_context_note"]
    assert "grade" in result["narration_context_note"]


def test_answer_coaching_signal_recoil_control_no_data_message_names_the_parser_gap():
    with patch.object(coaching_signal, "get_coaching_signals",
                      return_value={**SIGNALS, "recoil_control": None}):
        result = coaching_signal.answer_coaching_signal(
            "How is GreasyJam's recoil control?", _classification("recoil_control"))
    assert result["rows"] == []
    assert "predate" in result["error"]


def test_answer_coaching_signal_recoil_control_carries_spray_beside_rows():
    with patch.object(coaching_signal, "get_coaching_signals", return_value=SIGNALS):
        result = coaching_signal.answer_coaching_signal(
            "How is GreasyJam's recoil control?", _classification("recoil_control"))
    assert result["spray"] == SIGNALS["recoil_control"]["spray"]
    # Rows are unchanged: one per side, no paths anywhere near the LLM.
    assert {r["side"] for r in result["rows"]} == {"Attacker", "Defender"}
    assert all("paths" not in r and "spray" not in r for r in result["rows"])


def test_answer_coaching_signal_recoil_control_spray_none_passes_through():
    signals = {**SIGNALS, "recoil_control": {**SIGNALS["recoil_control"], "spray": None}}
    with patch.object(coaching_signal, "get_coaching_signals", return_value=signals):
        result = coaching_signal.answer_coaching_signal(
            "How is GreasyJam's recoil control?", _classification("recoil_control"))
    assert result["spray"] is None


def test_answer_coaching_signal_other_stat_types_have_no_spray_key():
    with patch.object(coaching_signal, "get_coaching_signals", return_value=SIGNALS):
        result = coaching_signal.answer_coaching_signal(
            "Which map is GreasyJam weakest on?", _classification("weakest_map"))
    assert "spray" not in result


def test_recoil_note_tells_the_model_the_chart_exists():
    note = coaching_signal.scope_note("recoil_control")
    assert "spray chart" in note and "individual bursts" in note


def test_dispatch_routes_recoil_control_to_the_coaching_signal_agent():
    assert "recoil_control" in dispatch.COACHING_SIGNAL_STAT_TYPES


def test_answer_coaching_signal_no_data_yet_is_an_error_not_empty_success():
    with patch.object(coaching_signal, "get_coaching_signals", return_value=None):
        result = coaching_signal.answer_coaching_signal(
            "Which map is NobodyReal weakest on?", _classification("weakest_map", usernames=("NobodyReal",)))

    assert result["rows"] == []
    assert result["error"] is not None
    assert "NobodyReal" in result["error"]


def test_answer_coaching_signal_signal_present_but_this_stat_type_missing():
    signals_missing_positioning = {**SIGNALS, "positioning_approach": None}
    with patch.object(coaching_signal, "get_coaching_signals", return_value=signals_missing_positioning):
        result = coaching_signal.answer_coaching_signal(
            "Should GreasyJam hold angles or swing more?", _classification("positioning_approach"))

    assert result["rows"] == []
    assert result["error"] is not None


def test_answer_coaching_signal_rejects_multiple_usernames():
    with patch.object(coaching_signal, "get_coaching_signals") as mock_fn:
        result = coaching_signal.answer_coaching_signal(
            "Which map are GreasyJam and Xquiset weakest on?",
            _classification("weakest_map", usernames=("GreasyJam", "Xquiset")),
        )

    assert result["rows"] == []
    assert result["error"] == "This is only supported for one player at a time."
    mock_fn.assert_not_called()


def test_answer_dispatches_coaching_signal_stat_types_to_answer_coaching_signal():
    classification = _classification("weakest_map")
    with patch.object(dispatch, "classify_intent", return_value=classification), \
         patch.object(dispatch, "answer_coaching_signal",
                      return_value={"sql": None, "rows": [{"map": "Bank", "accuracy": 41.2, "rounds": 4}],
                                    "error": None, "retries": 0,
                                    "source": "replay_coaching_signal"}) as mock_fn, \
         patch.object(narration, "narrate_rows", return_value="Some prose."):
        result = dispatch.answer("Which map is GreasyJam weakest on?", narrate=True)

    mock_fn.assert_called_once()
    assert result["source"] == "replay_coaching_signal"
    assert result["narration"] == "Some prose."


def test_answer_dispatches_accuracy_trend_to_answer_coaching_signal():
    # Issue #214: accuracy_trend must route through COACHING_SIGNAL_STAT_TYPES, not evaluation.
    classification = _classification("accuracy_trend")
    with patch.object(dispatch, "classify_intent", return_value=classification), \
         patch.object(dispatch, "answer_coaching_signal",
                      return_value={"sql": None, "rows": [{"side": "Attacker", "accuracy": 28.4,
                                                             "trend": "improving", "rounds": 20}],
                                    "error": None, "retries": 0,
                                    "source": "replay_coaching_signal"}) as mock_fn, \
         patch.object(narration, "narrate_rows", return_value="Some prose."):
        result = dispatch.answer("Is GreasyJam's aim improving?", narrate=True)

    mock_fn.assert_called_once()
    assert result["source"] == "replay_coaching_signal"


# --- rows must not be narrated under a scope no query applied (issue #268) ---

def test_scope_note_says_engagements_span_every_map_and_side():
    note = coaching_signal.scope_note("first_shooter_win_rate")
    assert "every map and both sides" in note
    assert "overall numbers" in note


def test_scope_note_describes_each_stat_types_own_breakdown():
    assert "one row per map" in coaching_signal.scope_note("weakest_map")
    assert "one row per side" in coaching_signal.scope_note("accuracy_trend")


def test_scope_note_is_none_for_an_unknown_stat_type():
    assert coaching_signal.scope_note("something_else") is None
