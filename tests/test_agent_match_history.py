from unittest.mock import patch

import agent

MATCH_ROWS = [
    {"match_id": "m3", "played_at": "2026-01-03T00:00:00Z", "map": "Bank", "mode": "QuickMatchBomb",
     "blue_score": 2, "orange_score": 6, "rounds_played": 1, "kills": 1, "deaths": 4,
     "shots_fired": 30, "shots_hit": 9, "shot_accuracy_pct": 30.0},
    {"match_id": "m2", "played_at": "2026-01-02T00:00:00Z", "map": "Chalet", "mode": "RankedBomb",
     "blue_score": 5, "orange_score": 2, "rounds_played": 1, "kills": 5, "deaths": 2,
     "shots_fired": 80, "shots_hit": 40, "shot_accuracy_pct": 50.0},
]


def _classification(usernames=("GreasyJam",), match_count=None, mode=None):
    return {"intent": "live_player", "usernames": list(usernames), "platform": None,
            "stat_type": "match_history", "operator": None, "playlist": None,
            "match_count": match_count, "mode": mode}


def test_answer_match_history_happy_path():
    with patch.object(agent, "get_match_history", return_value=MATCH_ROWS) as mock_fn:
        result = agent.answer_match_history("How did GreasyJam do in his last matches?",
                                             _classification())

    assert result["error"] is None
    assert result["source"] == "replay_match_history"
    assert result["rows"] == MATCH_ROWS
    mock_fn.assert_called_once_with("GreasyJam", None, None)


def test_answer_match_history_passes_through_count_and_mode():
    with patch.object(agent, "get_match_history", return_value=MATCH_ROWS) as mock_fn:
        agent.answer_match_history("How did GreasyJam do in his last 2 ranked matches?",
                                    _classification(match_count=2, mode="ranked"))

    mock_fn.assert_called_once_with("GreasyJam", 2, "ranked")


def test_answer_match_history_rejects_multiple_usernames():
    with patch.object(agent, "get_match_history") as mock_fn:
        result = agent.answer_match_history(
            "How did GreasyJam and Xquiset do in their last matches?",
            _classification(usernames=("GreasyJam", "Xquiset")),
        )

    assert result["rows"] == []
    assert result["error"] == "Match history is only supported for one player at a time."
    mock_fn.assert_not_called()


def test_answer_match_history_zero_matches_is_an_error_not_empty_success():
    with patch.object(agent, "get_match_history", return_value=[]):
        result = agent.answer_match_history("How did NobodyReal do in his last matches?",
                                             _classification(usernames=("NobodyReal",)))

    assert result["rows"] == []
    assert result["error"] is not None
    assert "NobodyReal" in result["error"]


def test_answer_dispatches_match_history_stat_type_to_answer_match_history():
    classification = _classification(match_count=5)
    with patch.object(agent, "classify_intent", return_value=classification), \
         patch.object(agent, "answer_match_history",
                      return_value={"sql": None, "rows": MATCH_ROWS, "error": None,
                                    "retries": 0, "source": "replay_match_history"}) as mock_fn, \
         patch.object(agent, "narrate_rows", return_value="Some prose."):
        result = agent.answer("How did GreasyJam do in his last 5 matches?", narrate=True)

    mock_fn.assert_called_once()
    assert result["source"] == "replay_match_history"
    assert result["narration"] == "Some prose."


DETAIL_FIXTURE = {
    "match_id": "m1", "played_at": "2026-01-01T00:00:00Z", "map": "Bank", "mode": "QuickMatchBomb",
    "blue_score": 5, "orange_score": 2,
    "rounds": [{"round_number": 0, "side": "Attacker", "operator": "Ash", "kills": 1,
                "deaths": 0, "headshots": 1, "headshot_pct": 100.0, "is_clutch": True}],
    "engagements": [],
    "play_by_play": ["GreasyJam killed Bot1"],
}


def test_explain_match_detail_calls_run_explanation_model():
    with patch.object(agent, "_run_explanation_model", return_value="Great match!") as mock_fn:
        result = agent._explain_match_detail("How did I do?", DETAIL_FIXTURE)

    assert result == "Great match!"
    mock_fn.assert_called_once()
    args, _ = mock_fn.call_args
    prompt, system = args
    assert "Bank" in prompt
    assert "GreasyJam killed Bot1" in prompt
    assert system == agent.MATCH_DETAIL_EXPLANATION_SYSTEM_PROMPT


def test_explain_match_detail_returns_none_on_explanation_failure():
    with patch.object(agent, "_run_explanation_model", return_value=None):
        result = agent._explain_match_detail("How did I do?", DETAIL_FIXTURE)

    assert result is None
