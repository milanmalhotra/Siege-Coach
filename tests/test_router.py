import json
from unittest.mock import patch

import router


def test_classify_intent_passes_through_operator():
    mocked_response = json.dumps({
        "intent": "live_player",
        "usernames": ["GreasyJam"],
        "platform": "uplay",
        "stat_type": "evaluation",
        "operator": "Ace",
    })
    with patch.object(router, "ask_model", return_value=mocked_response):
        result = router.classify_intent("How good is GreasyJam on Ace?")

    assert result["intent"] == "live_player"
    assert result["usernames"] == ["GreasyJam"]
    assert result["platform"] == "uplay"
    assert result["stat_type"] == "evaluation"
    assert result["operator"] == "Ace"


def test_classify_intent_operator_missing_defaults_to_none():
    mocked_response = json.dumps({
        "intent": "live_player",
        "usernames": ["GreasyJam"],
        "platform": "uplay",
        "stat_type": "evaluation",
        # no "operator" key at all -- simulates a roster-wide question
    })
    with patch.object(router, "ask_model", return_value=mocked_response):
        result = router.classify_intent("What's GreasyJam's Impact Score?")

    assert result["operator"] is None
    # other fields still pass through correctly
    assert result["intent"] == "live_player"
    assert result["usernames"] == ["GreasyJam"]
    assert result["platform"] == "uplay"
    assert result["stat_type"] == "evaluation"


def test_classify_intent_parse_failure_falls_back_with_operator_none():
    with patch.object(router, "ask_model", return_value="not json"):
        result = router.classify_intent("some question")

    assert result == {
        "intent": "historical",
        "usernames": [],
        "platform": None,
        "stat_type": None,
        "operator": None,
        "playlist": None,
    }


def test_classify_intent_passes_through_playlist():
    mocked_response = json.dumps({
        "intent": "live_player",
        "usernames": ["GreasyJam"],
        "platform": "uplay",
        "stat_type": "season_history",
        "operator": None,
        "playlist": "quick-match",
    })
    with patch.object(router, "ask_model", return_value=mocked_response):
        result = router.classify_intent("How's GreasyJam's quick match record across seasons?")

    assert result["playlist"] == "quick-match"


def test_classify_intent_playlist_missing_defaults_to_none():
    mocked_response = json.dumps({
        "intent": "live_player",
        "usernames": ["GreasyJam"],
        "platform": "uplay",
        "stat_type": "season_history",
        "operator": None,
        # no "playlist" key at all -- simulates a question naming no playlist
    })
    with patch.object(router, "ask_model", return_value=mocked_response):
        result = router.classify_intent("Is GreasyJam improving?")

    assert result["playlist"] is None
