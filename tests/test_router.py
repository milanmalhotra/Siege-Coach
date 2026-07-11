import json
from unittest.mock import patch

import siege_coach_backend.router as router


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
        "match_count": None,
        "mode": None,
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


def test_classify_intent_backfills_playlist_from_casual_when_llm_returns_null():
    # The LLM intermittently drops the "casual" -> quick-match normalization and returns a
    # null playlist. A deterministic keyword pass over the question text must recover it so the
    # season_history path doesn't silently fall through to the ranked default.
    mocked_response = json.dumps({
        "intent": "live_player",
        "usernames": ["GreasyJam"],
        "platform": "uplay",
        "stat_type": "season_history",
        "operator": None,
        "playlist": None,  # LLM missed it
    })
    with patch.object(router, "ask_model", return_value=mocked_response):
        result = router.classify_intent("How has GreasyJam done in casual over the past few seasons?")

    assert result["playlist"] == "quick-match"


def test_classify_intent_backfills_playlist_from_dual_front_phrasing():
    mocked_response = json.dumps({
        "intent": "live_player",
        "usernames": ["GreasyJam"],
        "platform": "uplay",
        "stat_type": "season_history",
        "operator": None,
        "playlist": None,
    })
    with patch.object(router, "ask_model", return_value=mocked_response):
        result = router.classify_intent("How has GreasyJam done in dual front over the past few seasons?")

    assert result["playlist"] == "dual-front"


def test_classify_intent_does_not_override_llm_provided_playlist():
    # When the LLM already extracted a playlist, the deterministic pass must not clobber it,
    # even if the question text also contains a different playlist keyword.
    mocked_response = json.dumps({
        "intent": "live_player",
        "usernames": ["GreasyJam"],
        "platform": "uplay",
        "stat_type": "season_history",
        "operator": None,
        "playlist": "event",
    })
    with patch.object(router, "ask_model", return_value=mocked_response):
        result = router.classify_intent("How has GreasyJam done in casual vs event this year?")

    assert result["playlist"] == "event"


def test_classify_intent_does_not_backfill_playlist_for_historical_intent():
    # "event" appears in the text but this is a historical question -- the prompt deliberately
    # keeps playlist null for historical/out_of_scope, and the backfill must respect that.
    mocked_response = json.dumps({
        "intent": "historical",
        "usernames": [],
        "platform": None,
        "stat_type": None,
        "operator": None,
        "playlist": None,
    })
    with patch.object(router, "ask_model", return_value=mocked_response):
        result = router.classify_intent("Which map was added in which event?")

    assert result["playlist"] is None


def test_classify_intent_backfill_leaves_playlist_null_when_no_keyword():
    mocked_response = json.dumps({
        "intent": "live_player",
        "usernames": ["GreasyJam"],
        "platform": "uplay",
        "stat_type": "season_history",
        "operator": None,
        "playlist": None,
    })
    with patch.object(router, "ask_model", return_value=mocked_response):
        result = router.classify_intent("Is GreasyJam improving over the past few seasons?")

    assert result["playlist"] is None


def test_classify_intent_passes_through_match_history_fields():
    mocked_response = json.dumps({
        "intent": "live_player",
        "usernames": ["GreasyJam"],
        "platform": None,
        "stat_type": "match_history",
        "operator": None,
        "playlist": None,
        "match_count": 3,
        "mode": "ranked",
    })
    with patch.object(router, "ask_model", return_value=mocked_response):
        result = router.classify_intent("How did GreasyJam do in his last 3 ranked matches?")

    assert result["stat_type"] == "match_history"
    assert result["match_count"] == 3
    assert result["mode"] == "ranked"


def test_classify_intent_match_history_fields_missing_default_to_none():
    mocked_response = json.dumps({
        "intent": "live_player",
        "usernames": ["GreasyJam"],
        "platform": None,
        "stat_type": "match_history",
        "operator": None,
        "playlist": None,
        # no "match_count" or "mode" keys at all -- simulates an unqualified question
    })
    with patch.object(router, "ask_model", return_value=mocked_response):
        result = router.classify_intent("How's GreasyJam been doing in his recent matches?")

    assert result["match_count"] is None
    assert result["mode"] is None
