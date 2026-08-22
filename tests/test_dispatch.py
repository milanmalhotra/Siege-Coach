import logging
from unittest.mock import patch

import siege_coach_backend.dispatch as dispatch
from siege_coach_backend.agents import sql as sql_agent


def test_resolve_followup_returns_question_unchanged_when_history_empty():
    with patch.object(dispatch, "ask_model") as mock_ask_model:
        result = dispatch.resolve_followup([], "What's my K/D on Ash?")

    assert result == "What's my K/D on Ash?"
    mock_ask_model.assert_not_called()


def test_resolve_followup_rewrites_using_history():
    history = [{"question": "What's my K/D on Ash?", "answer": "Your K/D on Ash is 1.2."}]
    with patch.object(
        dispatch, "ask_model", return_value="What's my K/D on Ash on defense?"
    ) as mock_ask_model:
        result = dispatch.resolve_followup(history, "What about on defense?")

    assert result == "What's my K/D on Ash on defense?"
    mock_ask_model.assert_called_once()
    prompt_arg = mock_ask_model.call_args[0][0]
    assert "What's my K/D on Ash?" in prompt_arg
    assert "What about on defense?" in prompt_arg


def test_resolve_followup_falls_back_to_original_question_on_failure():
    history = [{"question": "Q1", "answer": "A1"}]
    with patch.object(dispatch, "ask_model", side_effect=RuntimeError("API down")):
        result = dispatch.resolve_followup(history, "What about on defense?")

    assert result == "What about on defense?"


def test_resolve_followup_falls_back_when_model_returns_empty_string():
    history = [{"question": "Q1", "answer": "A1"}]
    with patch.object(dispatch, "ask_model", return_value="   "):
        result = dispatch.resolve_followup(history, "What about on defense?")

    assert result == "What about on defense?"


def test_resolve_followup_falls_back_when_model_answers_instead_of_rewriting():
    # Regression test: real bug found via manual testing of the chat UI. Given history about
    # "whats greasyjam's best operator" and the follow-up "how did i perform in my last couple
    # games?", the model sometimes answers the question directly ("I don't have access to your
    # game history...") instead of rewriting it into a standalone question. That non-question
    # text then gets misclassified as out_of_scope by classify_intent() downstream. Any
    # non-question-shaped output must be treated as a failed resolution and fall back to the
    # original follow-up, exactly like the empty-string and exception cases above.
    history = [{"question": "whats greasyjam's best operator",
                "answer": "Ace leads on Attack, Thorn leads on Defense."}]
    with patch.object(
        dispatch, "ask_model",
        return_value="I don't have access to your game history or performance data.",
    ):
        result = dispatch.resolve_followup(history, "how did i perform in my last couple games?")

    assert result == "how did i perform in my last couple games?"


def test_resolve_followup_caps_history_to_last_six_turns():
    history = [{"question": f"Q{i}?", "answer": f"A{i}."} for i in range(10)]
    with patch.object(
        dispatch, "ask_model", return_value="What is my K/D?"
    ) as mock_ask_model:
        dispatch.resolve_followup(history, "and my K/D?")

    prompt_arg = mock_ask_model.call_args[0][0]
    for i in range(4):          # turns 0-3 dropped
        assert f"Q{i}?" not in prompt_arg
    for i in range(4, 10):      # turns 4-9 (the last 6) kept
        assert f"Q{i}?" in prompt_arg


def test_resolve_followup_truncates_long_answers():
    long_answer = "x" * 500
    history = [{"question": "How did I do?", "answer": long_answer}]
    with patch.object(
        dispatch, "ask_model", return_value="What was my score?"
    ) as mock_ask_model:
        dispatch.resolve_followup(history, "what about my score?")

    prompt_arg = mock_ask_model.call_args[0][0]
    assert "x" * dispatch.FOLLOWUP_MAX_ANSWER_CHARS + "..." in prompt_arg
    assert long_answer not in prompt_arg


def test_resolve_followup_keeps_short_answers_untruncated():
    history = [{"question": "How did I do?", "answer": "a" * 200}]
    with patch.object(
        dispatch, "ask_model", return_value="What was my score?"
    ) as mock_ask_model:
        dispatch.resolve_followup(history, "what about my score?")

    prompt_arg = mock_ask_model.call_args[0][0]
    assert "a" * 200 in prompt_arg
    assert "a" * 200 + "..." not in prompt_arg


def test_default_username_backfills_empty_live_classification(monkeypatch):
    monkeypatch.setattr(dispatch, "classify_intent", lambda q: {
        "intent": "live_player", "usernames": [], "platform": None,
        "stat_type": "stats"})
    captured = {}

    def fake_answer_live(question, classification):
        captured.update(classification)
        return {"sql": None, "rows": [], "error": "x", "retries": 0, "source": "live"}
    monkeypatch.setattr(dispatch, "answer_live", fake_answer_live)

    dispatch.answer("how am I doing?", narrate=False, default_username="greasyjam")
    assert captured["usernames"] == ["greasyjam"]


def test_default_username_never_overrides_an_explicit_name(monkeypatch):
    monkeypatch.setattr(dispatch, "classify_intent", lambda q: {
        "intent": "live_player", "usernames": ["someoneelse"], "platform": None,
        "stat_type": "stats"})
    captured = {}

    def fake_answer_live(question, classification):
        captured.update(classification)
        return {"sql": None, "rows": [], "error": "x", "retries": 0, "source": "live"}
    monkeypatch.setattr(dispatch, "answer_live", fake_answer_live)

    dispatch.answer("how is someoneelse doing?", narrate=False,
                    default_username="greasyjam")
    assert captured["usernames"] == ["someoneelse"]


def test_default_username_does_not_touch_historical_intent(monkeypatch):
    monkeypatch.setattr(dispatch, "classify_intent", lambda q: {
        "intent": "historical", "usernames": [], "platform": None, "stat_type": None})
    monkeypatch.setattr(dispatch, "get_schema_context", lambda q: "schema")
    monkeypatch.setattr(dispatch, "ask_model", lambda *a, **k: "SELECT 1 FROM maps")
    monkeypatch.setattr(dispatch, "run_query", lambda sql: [{"one": 1}])

    result = dispatch.answer("which map has the most rounds?", narrate=False,
                             default_username="greasyjam")
    assert result["source"] == "sql"


def test_answer_never_raises_when_initial_sql_generation_fails(monkeypatch):
    monkeypatch.setattr(dispatch, "classify_intent", lambda q: {
        "intent": "historical", "usernames": [], "platform": None, "stat_type": None})
    monkeypatch.setattr(dispatch, "get_schema_context", lambda q: "schema")

    def boom(*a, **k):
        raise RuntimeError("api down")
    monkeypatch.setattr(dispatch, "ask_model", boom)

    result = dispatch.answer("which operator has the highest win rate?", narrate=False)

    assert result["error"] == "api down"
    assert result["source"] == "sql"
    assert result["rows"] == []
    assert result["sql"] is None
    assert result["retries"] == 0


def test_answer_never_raises_when_sql_regeneration_fails_mid_retry(monkeypatch):
    monkeypatch.setattr(dispatch, "classify_intent", lambda q: {
        "intent": "historical", "usernames": [], "platform": None, "stat_type": None})
    monkeypatch.setattr(dispatch, "get_schema_context", lambda q: "schema")

    calls = {"n": 0}

    def ask_model_side_effect(*a, **k):
        calls["n"] += 1
        if calls["n"] == 1:
            return "SELECT bad_column FROM round_performance"
        raise RuntimeError("api down mid-retry")
    monkeypatch.setattr(dispatch, "ask_model", ask_model_side_effect)

    def run_query_raises(sql):
        raise ValueError("column bad_column does not exist")
    monkeypatch.setattr(dispatch, "run_query", run_query_raises)

    result = dispatch.answer("which operator has the highest win rate?", narrate=False, max_retries=2)

    assert result["error"] == "api down mid-retry"
    assert result["source"] == "sql"
    assert result["rows"] == []
    assert result["retries"] == 0


# --- an all-NULL aggregate is a miss, not an answer (issue #270) ---

def _sql_classification():
    return {"intent": "historical", "usernames": [], "platform": None, "stat_type": None,
            "operator": None, "playlist": None, "match_count": None, "mode": None,
            "map": None, "date_phrase": None, "match_offset": None, "season_named": False}


def test_answer_retries_when_the_aggregate_comes_back_all_null(monkeypatch):
    monkeypatch.setattr(dispatch, "classify_intent", lambda q: _sql_classification())
    monkeypatch.setattr(dispatch, "get_schema_context", lambda q: "SCHEMA")
    monkeypatch.setattr(dispatch, "ask_model", lambda *a, **k: "SELECT 1 FROM maps;")
    results = [[{"win_rate_pct": None}], [{"win_rate_pct": 51.2}]]
    monkeypatch.setattr(dispatch, "run_query", lambda sql: results.pop(0))
    monkeypatch.setattr(dispatch, "_attach_narration", lambda q, r: r)

    result = dispatch.answer("should i ban kafe")

    assert result["rows"] == [{"win_rate_pct": 51.2}]
    assert result["error"] is None
    assert result["retries"] == 1


def test_answer_reports_a_persistent_all_null_result_as_no_match(monkeypatch):
    monkeypatch.setattr(dispatch, "classify_intent", lambda q: _sql_classification())
    monkeypatch.setattr(dispatch, "get_schema_context", lambda q: "SCHEMA")
    monkeypatch.setattr(dispatch, "ask_model", lambda *a, **k: "SELECT 1 FROM maps;")
    monkeypatch.setattr(dispatch, "run_query", lambda sql: [{"a": None, "b": None}])
    monkeypatch.setattr(dispatch, "_attach_narration", lambda q, r: r)

    result = dispatch.answer("should i ban kafe")

    assert result["rows"] == []
    assert result["error"] == dispatch.NO_ROWS_MATCHED_ANSWER
    # The player-facing sentence must not be the model-facing diagnostic.
    assert "WHERE clause" not in result["error"]


def test_answer_still_returns_a_row_that_has_any_real_value(monkeypatch):
    monkeypatch.setattr(dispatch, "classify_intent", lambda q: _sql_classification())
    monkeypatch.setattr(dispatch, "get_schema_context", lambda q: "SCHEMA")
    monkeypatch.setattr(dispatch, "ask_model", lambda *a, **k: "SELECT 1 FROM maps;")
    monkeypatch.setattr(dispatch, "run_query", lambda sql: [{"map": "Kafe", "pct": None}])
    monkeypatch.setattr(dispatch, "_attach_narration", lambda q, r: r)

    result = dispatch.answer("should i ban kafe")

    assert result["error"] is None
    assert result["retries"] == 0


# --- a fabricated constant SELECT is a refusal, not data (issue #312) ---

def test_answer_refuses_a_constant_select_instead_of_returning_it_as_a_row(monkeypatch):
    monkeypatch.setattr(dispatch, "classify_intent", lambda q: _sql_classification())
    monkeypatch.setattr(dispatch, "get_schema_context", lambda q: "SCHEMA")
    monkeypatch.setattr(
        dispatch, "ask_model",
        lambda *a, **k: "SELECT 'No headshot data available in the schema' AS note;")

    def run_query_must_not_run(sql):
        raise AssertionError("a query with nothing to read must never reach the database")
    monkeypatch.setattr(dispatch, "run_query", run_query_must_not_run)

    result = dispatch.answer("which weapon has the highest headshot percentage?", narrate=False)

    assert result["rows"] == []
    assert result["error"] == dispatch.NOT_IN_DATASET_ANSWER
    assert result["source"] == "sql"
    assert result["retries"] == 0


def test_answer_does_not_retry_a_constant_select(monkeypatch):
    """The schema will not have grown a column between attempts, so a second generation only
    costs an LLM call."""
    monkeypatch.setattr(dispatch, "classify_intent", lambda q: _sql_classification())
    monkeypatch.setattr(dispatch, "get_schema_context", lambda q: "SCHEMA")
    calls = {"n": 0}

    def counted(*a, **k):
        calls["n"] += 1
        return "SELECT 'not tracked' AS note;"
    monkeypatch.setattr(dispatch, "ask_model", counted)
    monkeypatch.setattr(dispatch, "run_query", lambda sql: [{"note": "not tracked"}])

    dispatch.answer("which weapon has the highest headshot percentage?", narrate=False)

    assert calls["n"] == 1


def test_answer_counts_a_prose_response_in_its_summary_line(monkeypatch, caplog):
    """A model that answers in prose must not read as a transient database failure."""
    monkeypatch.setattr(dispatch, "classify_intent", lambda q: _sql_classification())
    monkeypatch.setattr(dispatch, "get_schema_context", lambda q: "SCHEMA")
    replies = ["There is no headshot column in the schema.", "SELECT 1 FROM maps;"]
    monkeypatch.setattr(dispatch, "ask_model", lambda *a, **k: replies.pop(0))

    def run_query_with_the_real_guardrail(sql):
        sql_agent.validate_generated_sql(sql)
        return [{"one": 1}]
    monkeypatch.setattr(dispatch, "run_query", run_query_with_the_real_guardrail)

    with caplog.at_level(logging.INFO):
        result = dispatch.answer("which weapon has the highest headshot percentage?",
                                 narrate=False)

    assert result["error"] is None
    assert result["retries"] == 1
    summary = [r.message for r in caplog.records if r.message.startswith("answer ")]
    assert any("non_sql_attempts=1" in line for line in summary)
    assert any("returned prose, not SQL" in r.getMessage() for r in caplog.records)


# --- a first-person comparison must not lose the signed-in player (issue #271) ---

def _backfill(question, usernames, default="GreasyJam"):
    return dispatch._backfill_self_into_comparison(question, usernames, default)


def test_comparison_adds_the_signed_in_player_the_classifier_dropped():
    assert _backfill("Compare me and Spoit", ["Spoit"]) == ["GreasyJam", "Spoit"]


def test_comparison_keeps_the_order_the_question_used():
    assert _backfill("Spoit vs me, who's better?", ["Spoit"]) == ["Spoit", "GreasyJam"]
    assert _backfill("who is better, me or Spoit?", ["Spoit"]) == ["GreasyJam", "Spoit"]


def test_first_person_without_comparison_wording_stays_one_player():
    """"how do I counter Spoit" is a lookup about Spoit, not a comparison."""
    assert _backfill("how do I counter Spoit", ["Spoit"]) == ["Spoit"]


def test_comparison_without_a_first_person_reference_is_untouched():
    assert _backfill("compare Spoit and Beaulo", ["Spoit", "Beaulo"]) == ["Spoit", "Beaulo"]


def test_backfill_does_not_duplicate_the_signed_in_player():
    assert _backfill("compare me and GreasyJam", ["greasyjam"]) == ["greasyjam"]


def test_backfill_leaves_an_already_two_player_comparison_alone():
    """live.py handles at most two players."""
    assert _backfill("compare me, Spoit and Beaulo", ["Spoit", "Beaulo"]) == ["Spoit", "Beaulo"]


def test_backfill_is_a_no_op_without_a_signed_in_gamertag():
    assert dispatch._backfill_self_into_comparison("compare me and Spoit", ["Spoit"], None) \
        == ["Spoit"]


def test_first_person_match_is_word_bounded():
    """"Mira" and "Iana" contain "i"/"I" but are not first-person references."""
    assert _backfill("is Spoit better with Mira or Iana", ["Spoit"]) == ["Spoit"]


# --- the follow-up rewriter must not inherit scope or flip person (issue #283) ---

def test_followup_prompt_forbids_inheriting_an_unasked_scope():
    prompt = dispatch.FOLLOWUP_RESOLUTION_SYSTEM_PROMPT
    assert "Never add a map, a date or a specific match the follow-up did not ask for" in prompt


def test_followup_prompt_keeps_the_askers_point_of_view():
    """The rewriter turned "my last match" into "your last match", which classify_intent then
    correctly refused as out_of_scope -- a false refusal on 3 of 6 runs."""
    prompt = dispatch.FOLLOWUP_RESOLUTION_SYSTEM_PROMPT
    assert 'stays' in prompt and '"my"' in prompt
    assert 'never rewrite it to "your"' in prompt


def test_followup_prompt_treats_a_new_name_as_a_replacement():
    prompt = dispatch.FOLLOWUP_RESOLUTION_SYSTEM_PROMPT
    assert "REPLACES the previous subject" in prompt


def test_followup_prompt_forbids_reading_a_name_as_a_place():
    """"What about Twitch" was rewritten to "on Twitch", which produced map='Twitch'."""
    assert "never \"on Thorn\"" in dispatch.FOLLOWUP_RESOLUTION_SYSTEM_PROMPT


# --- every answer() path names its data source ---

# The chat UI derives its on-screen provenance badge from `source` alone, so a return path
# that omits it silently drops the badge and the answer reads as if it came from nowhere.
DOCUMENTED_SOURCES = {"sql", "live", "replay_match_history", "replay_match_detail",
                      "replay_coaching_signal", "out_of_scope", "proxy"}


def test_out_of_scope_refusal_names_its_source(monkeypatch):
    monkeypatch.setattr(dispatch, "classify_intent", lambda q: {
        "intent": "out_of_scope", "usernames": [], "platform": None, "stat_type": None})

    result = dispatch.answer("what is the capital of France?", narrate=False)
    assert result["source"] == "out_of_scope"


def test_a_proxy_block_names_its_source(monkeypatch):
    monkeypatch.setattr(dispatch.proxy_client, "blocked_reason",
                        lambda scope: "Invite code rejected")

    result = dispatch.answer("how am I doing?", narrate=False)
    assert result["source"] == "proxy"


def test_historical_success_names_its_source(monkeypatch):
    monkeypatch.setattr(dispatch, "classify_intent", lambda q: {
        "intent": "historical", "usernames": [], "platform": None, "stat_type": None})
    monkeypatch.setattr(dispatch, "get_schema_context", lambda q: "schema")
    monkeypatch.setattr(dispatch, "ask_model", lambda *a, **k: "SELECT 1 FROM maps")
    monkeypatch.setattr(dispatch, "run_query", lambda sql: [{"one": 1}])

    result = dispatch.answer("which map has the most rounds?", narrate=False)
    assert result["source"] == "sql"


def test_historical_generation_failure_still_names_its_source(monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("API down")
    monkeypatch.setattr(dispatch, "classify_intent", lambda q: {
        "intent": "historical", "usernames": [], "platform": None, "stat_type": None})
    monkeypatch.setattr(dispatch, "get_schema_context", lambda q: "schema")
    monkeypatch.setattr(dispatch, "ask_model", boom)

    result = dispatch.answer("which map has the most rounds?", narrate=False)
    assert result["error"]
    assert result["source"] == "sql"


def test_historical_query_failure_still_names_its_source(monkeypatch):
    def boom(sql):
        raise RuntimeError("relation does not exist")
    monkeypatch.setattr(dispatch, "classify_intent", lambda q: {
        "intent": "historical", "usernames": [], "platform": None, "stat_type": None})
    monkeypatch.setattr(dispatch, "get_schema_context", lambda q: "schema")
    monkeypatch.setattr(dispatch, "ask_model", lambda *a, **k: "SELECT nope")
    monkeypatch.setattr(dispatch, "run_query", boom)

    result = dispatch.answer("which map has the most rounds?", narrate=False, max_retries=0)
    assert result["error"]
    assert result["source"] == "sql"


def test_a_live_answers_source_is_one_the_ui_knows_about(monkeypatch):
    monkeypatch.setattr(dispatch, "classify_intent", lambda q: {
        "intent": "live_player", "usernames": ["greasyjam"], "platform": None,
        "stat_type": "stats"})
    monkeypatch.setattr(dispatch, "answer_live", lambda q, c: {
        "sql": None, "rows": [], "error": None, "retries": 0, "source": "live"})

    result = dispatch.answer("how am I doing?", narrate=False)
    assert result["source"] in DOCUMENTED_SOURCES
