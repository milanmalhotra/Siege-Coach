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
        "map": None,
        "date_phrase": None,
        "match_offset": None,
        "evaluation_polarity": None,
        "season_named": False,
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


def _match_history_response(mode=None, **over):
    body = {
        "intent": "live_player",
        "usernames": ["GreasyJam"],
        "platform": "uplay",
        "stat_type": "match_history",
        "operator": None,
        "playlist": None,
        "match_count": 3,
        "mode": mode,
    }
    body.update(over)
    return json.dumps(body)


def test_classify_intent_backfills_mode_from_text_when_llm_returns_null():
    # Issue #9: `playlist` got a deterministic keyword backfill in v3.20; `mode` carries the
    # identical LLM-drop risk on match_history questions and had none. A dropped mode applies
    # no filter at all, so the answer silently widens to every playlist's matches.
    with patch.object(router, "ask_model", return_value=_match_history_response()):
        result = router.classify_intent("How did GreasyJam's last 3 ranked games go?")

    assert result["mode"] == "ranked"


def test_classify_intent_backfills_mode_from_informal_casual_phrasing():
    with patch.object(router, "ask_model", return_value=_match_history_response()):
        result = router.classify_intent("How did my last 3 casual games go?")

    assert result["mode"] == "quick-match"


def test_classify_intent_does_not_override_llm_provided_mode():
    with patch.object(router, "ask_model", return_value=_match_history_response(mode="quick-match")):
        result = router.classify_intent("How did GreasyJam's last 3 ranked games go?")

    assert result["mode"] == "quick-match"


def test_classify_intent_does_not_backfill_mode_for_non_match_history_stat_types():
    # The prompt scopes `mode` to match_history only; the caller ignores it elsewhere, so
    # inventing one for a season_history question would be noise at best.
    with patch.object(router, "ask_model",
                      return_value=_match_history_response(stat_type="season_history")):
        result = router.classify_intent("How has GreasyJam done in ranked over the past few seasons?")

    assert result["mode"] is None


def test_classify_intent_leaves_mode_null_when_no_keyword_present():
    with patch.object(router, "ask_model", return_value=_match_history_response()):
        result = router.classify_intent("How did GreasyJam's last 3 games go?")

    assert result["mode"] is None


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


def test_classify_intent_passes_through_map():
    # Issue #204: a map named on a match_history question must reach the caller so it can
    # filter get_match_history()/get_match_detail() -- previously silently dropped.
    mocked_response = json.dumps({
        "intent": "live_player",
        "usernames": ["GreasyJam"],
        "platform": None,
        "stat_type": "match_history",
        "operator": None,
        "playlist": None,
        "match_count": None,
        "mode": None,
        "map": "Border",
    })
    with patch.object(router, "ask_model", return_value=mocked_response):
        result = router.classify_intent("How did GreasyJam do in his last match on Border?")

    assert result["map"] == "Border"


def test_classify_intent_map_missing_defaults_to_none():
    mocked_response = json.dumps({
        "intent": "live_player",
        "usernames": ["GreasyJam"],
        "platform": None,
        "stat_type": "match_history",
        "operator": None,
        "playlist": None,
        "match_count": 3,
        "mode": None,
        # no "map" key at all -- simulates a question naming no map
    })
    with patch.object(router, "ask_model", return_value=mocked_response):
        result = router.classify_intent("How did GreasyJam do in his last 3 matches?")

    assert result["map"] is None


def test_classify_intent_passes_through_date_phrase_and_match_offset():
    mocked_response = json.dumps({
        "intent": "live_player",
        "usernames": ["GreasyJam"],
        "platform": None,
        "stat_type": "match_history",
        "operator": None,
        "playlist": None,
        "match_count": None,
        "mode": None,
        "map": None,
        "date_phrase": "last Tuesday",
        "match_offset": 1,
    })
    with patch.object(router, "ask_model", return_value=mocked_response):
        result = router.classify_intent(
            "How did GreasyJam do in the match before his last one, last Tuesday?")

    assert result["date_phrase"] == "last Tuesday"
    assert result["match_offset"] == 1


def test_classify_intent_date_phrase_and_match_offset_missing_default_to_none():
    mocked_response = json.dumps({
        "intent": "live_player",
        "usernames": ["GreasyJam"],
        "platform": None,
        "stat_type": "match_history",
        "operator": None,
        "playlist": None,
        "match_count": 3,
        "mode": None,
        "map": None,
        # no "date_phrase" or "match_offset" keys at all
    })
    with patch.object(router, "ask_model", return_value=mocked_response):
        result = router.classify_intent("How did GreasyJam do in his last 3 matches?")

    assert result["date_phrase"] is None
    assert result["match_offset"] is None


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


def _stats_response(season_named=None, usernames=None):
    resp = {
        "intent": "live_player",
        "usernames": usernames or ["GreasyJam"],
        "platform": None,
        "stat_type": "stats",
        "operator": None,
        "playlist": None,
    }
    if season_named is not None:
        resp["season_named"] = season_named
    return json.dumps(resp)


def test_classify_intent_passes_through_season_named_true():
    with patch.object(router, "ask_model", return_value=_stats_response(season_named=True)):
        result = router.classify_intent("What's GreasyJam's rank this season?")

    assert result["season_named"] is True


def test_classify_intent_season_named_missing_defaults_to_false():
    # No "season_named" key at all -- simulates a question that doesn't name a season.
    with patch.object(router, "ask_model", return_value=_stats_response()):
        result = router.classify_intent("Who's better, GreasyJam or Xquiset?")

    assert result["season_named"] is False


def test_classify_intent_backfills_season_named_from_season_code_when_llm_returns_false():
    # Issue #154: a false negative here is the dangerous direction -- it would silently
    # redirect a question that DID name a season to the career rollup instead. Deterministic
    # recovery mirrors the existing playlist/mode backfill pattern.
    with patch.object(router, "ask_model", return_value=_stats_response(season_named=False)):
        result = router.classify_intent("What was GreasyJam's rank in Y8S2?")

    assert result["season_named"] is True


def test_classify_intent_backfills_season_named_from_this_season_phrasing():
    with patch.object(router, "ask_model", return_value=_stats_response(season_named=False)):
        result = router.classify_intent("What's GreasyJam's rank this season?")

    assert result["season_named"] is True


def test_classify_intent_does_not_override_llm_true_season_named():
    # The model already said true (e.g. "current season" phrasing the text-backfill regex
    # doesn't cover) -- the backfill must never downgrade it back to false.
    with patch.object(router, "ask_model", return_value=_stats_response(season_named=True)):
        result = router.classify_intent("What's GreasyJam's overall rank?")

    assert result["season_named"] is True


def test_classify_intent_leaves_season_named_false_when_no_season_keyword_present():
    with patch.object(router, "ask_model", return_value=_stats_response(season_named=False)):
        result = router.classify_intent("Who's better, GreasyJam or Xquiset?")

    assert result["season_named"] is False


# --- a named Impact Score must not be displaced by a temporal qualifier (issue #263) ---

def _classified(stat_type, usernames=("GreasyJam",), intent="live_player"):
    return json.dumps({
        "intent": intent, "usernames": list(usernames), "platform": "uplay",
        "stat_type": stat_type, "operator": None, "playlist": None, "match_count": None,
        "mode": None, "map": None, "date_phrase": None, "match_offset": None,
        "evaluation_polarity": None, "season_named": False,
    })


def test_impact_score_question_pins_evaluation_over_match_history():
    with patch.object(router, "ask_model", return_value=_classified("match_history")):
        result = router.classify_intent("What is my Impact Score in my last match?")
    assert result["stat_type"] == "evaluation"


def test_impact_score_pin_is_case_insensitive():
    with patch.object(router, "ask_model", return_value=_classified("match_history")):
        result = router.classify_intent("whats my IMPACT SCORE on Border last night")
    assert result["stat_type"] == "evaluation"


def test_impact_score_pin_leaves_a_two_player_comparison_alone():
    """The prompt deliberately keeps two-player comparisons off the evaluation path."""
    with patch.object(router, "ask_model",
                      return_value=_classified("stats", usernames=("GreasyJam", "Spoit"))):
        result = router.classify_intent("compare my Impact Score to Spoit's")
    assert result["stat_type"] == "stats"


def test_impact_score_pin_does_not_touch_other_questions():
    with patch.object(router, "ask_model", return_value=_classified("match_history")):
        result = router.classify_intent("how did my last match go?")
    assert result["stat_type"] == "match_history"


def test_router_prompt_lists_recoil_control():
    assert '"recoil_control"' in router.CLASSIFY_SYSTEM_PROMPT


def test_impact_score_pin_does_not_apply_to_historical_intent():
    with patch.object(router, "ask_model",
                      return_value=_classified("match_history", usernames=(), intent="historical")):
        result = router.classify_intent("what is the impact score formula?")
    assert result["stat_type"] == "match_history"
