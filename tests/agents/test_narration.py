import logging
from unittest.mock import patch

import pytest

import siege_coach_backend.dispatch as dispatch
import siege_coach_backend.agents.narration as narration

ROWS = [
    {"season": 42, "season_name": "System Override", "matches_played": 32,
     "matches_won": 15, "matches_lost": 17, "kd_ratio": 1.048, "player": "greasyjam"},
    {"season": 41, "season_name": "Silent Hunt", "matches_played": 80,
     "matches_won": 44, "matches_lost": 36, "kd_ratio": 0.967, "player": "greasyjam"},
]


def test_narrate_rows_returns_model_prose():
    prose = "You went 15-17 in System Override with a 1.05 K/D, down from 44-36 in Silent Hunt."
    with patch.object(narration, "ask_model", return_value=prose) as mock_ask_model:
        result = narration.narrate_rows("how did i perform in my last couple games?", ROWS)

    assert result == prose
    mock_ask_model.assert_called_once()
    prompt_arg = mock_ask_model.call_args[0][0]
    assert "how did i perform in my last couple games?" in prompt_arg
    assert "System Override" in prompt_arg


def test_narrate_rows_returns_none_for_empty_rows_without_calling_model():
    with patch.object(narration, "ask_model") as mock_ask_model:
        result = narration.narrate_rows("any question", [])

    assert result is None
    mock_ask_model.assert_not_called()


def test_narrate_rows_returns_none_when_model_returns_empty_string():
    with patch.object(narration, "ask_model", return_value="   "):
        result = narration.narrate_rows("any question", ROWS)

    assert result is None


def test_narrate_rows_returns_none_when_model_output_too_long():
    with patch.object(narration, "ask_model", return_value="x" * 601):
        result = narration.narrate_rows("any question", ROWS)

    assert result is None


def test_narrate_rows_accepts_output_at_exactly_600_chars():
    prose = "x" * 600
    with patch.object(narration, "ask_model", return_value=prose):
        result = narration.narrate_rows("any question", ROWS)

    assert result == prose


def test_narrate_rows_returns_none_when_model_raises():
    with patch.object(narration, "ask_model", side_effect=RuntimeError("API down")):
        result = narration.narrate_rows("any question", ROWS)

    assert result is None


def test_narrate_rows_uses_prose_temperature():
    """Prose calls must explicitly opt up to temperature=1.0 -- ask_model()'s default
    is 0.0 (decision-step determinism), which would silently chill the coach voice."""
    with patch.object(narration, "ask_model", return_value="A fine answer.") as mock_ask:
        narration.narrate_rows("How did I do?", [{"kills": 5}])
    assert mock_ask.call_args.kwargs.get("temperature") == 1.0


def test_narrate_rows_caps_prompt_at_30_rows_and_mentions_total():
    many_rows = [{"operator": f"op{i}", "rounds": i} for i in range(50)]
    with patch.object(narration, "ask_model", return_value="Plenty of operators.") as mock_ask_model:
        result = narration.narrate_rows("which operators do i play?", many_rows)

    assert result == "Plenty of operators."
    prompt_arg = mock_ask_model.call_args[0][0]
    assert "op29" in prompt_arg      # 30th row (0-indexed) is included
    assert "op30" not in prompt_arg  # 31st row is not
    assert "50" in prompt_arg        # true total is stated for the model to mention


def _live_classification():
    return {"intent": "live_player", "usernames": ["greasyjam"],
            "platform": "uplay", "stat_type": "season_history"}


def test_answer_attaches_narration_for_live_rows_result():
    live_result = {"sql": None, "rows": ROWS, "error": None, "retries": 0,
                   "source": "live", "live_meta": {}}
    with patch.object(dispatch, "classify_intent", return_value=_live_classification()), \
         patch.object(dispatch, "answer_live", return_value=live_result), \
         patch.object(narration, "narrate_rows", return_value="Coach prose.") as mock_narrate:
        result = dispatch.answer("how did i perform?")

    assert result["narration"] == "Coach prose."
    mock_narrate.assert_called_once_with("how did i perform?", ROWS, context_note=None)


def test_answer_attaches_narration_for_sql_rows_result():
    sql_rows = [{"operator": "ash", "rounds": 120}]
    with patch.object(dispatch, "classify_intent",
                      return_value={"intent": "historical", "usernames": [],
                                    "platform": None, "stat_type": None}), \
         patch.object(dispatch, "ask_model", return_value="SELECT 1 FROM maps;"), \
         patch.object(dispatch, "run_query", return_value=sql_rows), \
         patch.object(narration, "narrate_rows", return_value="Ash prose.") as mock_narrate:
        result = dispatch.answer("most played operator?")

    assert result["source"] == "sql"
    assert result["narration"] == "Ash prose."
    mock_narrate.assert_called_once_with("most played operator?", sql_rows, context_note=None)


def test_answer_skips_narration_for_out_of_scope():
    with patch.object(dispatch, "classify_intent",
                      return_value={"intent": "out_of_scope"}), \
         patch.object(narration, "narrate_rows") as mock_narrate:
        result = dispatch.answer("what's the weather?")

    assert "narration" not in result
    mock_narrate.assert_not_called()


def test_answer_skips_narration_for_evaluation():
    eval_result = {"scores": {"operator": "Ace", "total": 61.0}, "explanation": "…",
                   "error": None, "retries": 0, "source": "live", "live_meta": {}}
    classification = {**_live_classification(), "stat_type": "evaluation"}
    with patch.object(dispatch, "classify_intent", return_value=classification), \
         patch.object(dispatch, "answer_evaluation", return_value=eval_result), \
         patch.object(narration, "narrate_rows") as mock_narrate:
        result = dispatch.answer("evaluate me")

    assert "narration" not in result
    mock_narrate.assert_not_called()


def test_answer_skips_narration_for_errored_live_result():
    errored = {"sql": None, "rows": [], "error": "No data returned.", "retries": 0,
               "source": "live", "live_meta": {}}
    with patch.object(dispatch, "classify_intent", return_value=_live_classification()), \
         patch.object(dispatch, "answer_live", return_value=errored), \
         patch.object(narration, "narrate_rows") as mock_narrate:
        result = dispatch.answer("how did i perform?")

    assert "narration" not in result
    mock_narrate.assert_not_called()


def test_answer_narrate_false_skips_narration_for_live_rows_result():
    live_result = {"sql": None, "rows": ROWS, "error": None, "retries": 0,
                   "source": "live", "live_meta": {}}
    with patch.object(dispatch, "classify_intent", return_value=_live_classification()), \
         patch.object(dispatch, "answer_live", return_value=live_result), \
         patch.object(narration, "narrate_rows") as mock_narrate:
        result = dispatch.answer("how did i perform?", narrate=False)

    assert "narration" not in result
    mock_narrate.assert_not_called()


def test_attach_narration_warns_the_model_off_season_framing_for_replay_match_history(monkeypatch):
    captured = {}
    def fake_ask_model(prompt, system=None, temperature=None):
        captured["prompt"] = prompt
        return "You went 9-5 last game."
    monkeypatch.setattr(narration, "ask_model", fake_ask_model)

    result = {"source": "replay_match_history", "rows": [{"map": "Chalet"}], "error": None}
    narration._attach_narration("how did I do?", result)

    assert "no season concept" in captured["prompt"]


def test_attach_narration_warns_the_model_off_season_framing_for_replay_coaching_signal(monkeypatch):
    captured = {}
    def fake_ask_model(prompt, system=None, temperature=None):
        captured["prompt"] = prompt
        return "Kafe is your weakest map."
    monkeypatch.setattr(narration, "ask_model", fake_ask_model)

    result = {"source": "replay_coaching_signal", "rows": [{"map": "Kafe"}], "error": None}
    narration._attach_narration("what's my weakest map?", result)

    assert "no season concept" in captured["prompt"]


def test_attach_narration_does_not_add_the_season_note_for_sql_source(monkeypatch):
    captured = {}
    def fake_ask_model(prompt, system=None, temperature=None):
        captured["prompt"] = prompt
        return "Tachanka has the highest win rate."
    monkeypatch.setattr(narration, "ask_model", fake_ask_model)

    result = {"source": "sql", "rows": [{"name": "Tachanka"}], "error": None}
    narration._attach_narration("best operator?", result)

    assert "no season concept" not in captured["prompt"]


def test_attach_narration_drops_output_that_still_mentions_season_for_replay_sources(monkeypatch):
    monkeypatch.setattr(narration, "ask_model", lambda *a, **k: "In Season 5, you did well.")

    result = {"source": "replay_coaching_signal", "rows": [{"map": "Kafe"}], "error": None}
    out = narration._attach_narration("how am I doing?", result)

    assert out["narration"] is None


def test_attach_narration_keeps_output_that_correctly_avoids_season_for_replay_sources(monkeypatch):
    monkeypatch.setattr(narration, "ask_model", lambda *a, **k: "Kafe is your weakest map.")

    result = {"source": "replay_coaching_signal", "rows": [{"map": "Kafe"}], "error": None}
    out = narration._attach_narration("what's my weakest map?", result)

    assert out["narration"] == "Kafe is your weakest map."


def test_attach_narration_does_not_drop_output_containing_seasoned_for_replay_sources(monkeypatch):
    # Word-boundary regression check: "seasoned" must not false-positive the season backstop
    # (issue #150 follow-up from the final-review sweep).
    monkeypatch.setattr(narration, "ask_model",
                         lambda *a, **k: "You look like a seasoned Bandit player.")

    result = {"source": "replay_coaching_signal", "rows": [{"map": "Kafe"}], "error": None}
    out = narration._attach_narration("how am I doing on Bandit?", result)

    assert out["narration"] == "You look like a seasoned Bandit player."


def test_attach_narration_still_drops_output_mentioning_seasons_plural_for_replay_sources(monkeypatch):
    monkeypatch.setattr(narration, "ask_model", lambda *a, **k: "Across recent seasons, you improved.")

    result = {"source": "replay_match_history", "rows": [{"map": "Chalet"}], "error": None}
    out = narration._attach_narration("how have I improved?", result)

    assert out["narration"] is None


def test_attach_narration_logs_when_it_drops_a_season_mention(caplog):
    with patch.object(narration, "ask_model", return_value="In Season 5, you did well."):
        # rounds: 5 keeps the #121 numeric guard satisfied for prose mentioning "Season 5", so
        # this test keeps isolating the season backstop.
        result = {"source": "replay_coaching_signal", "rows": [{"map": "Kafe", "rounds": 5}],
                  "error": None}
        with caplog.at_level(logging.INFO):
            out = narration._attach_narration("how am I doing?", result)

    assert out["narration"] is None
    assert any("_attach_narration" in r.message for r in caplog.records)
    assert any(r.levelno == logging.INFO for r in caplog.records)


# --- issue #156: hyphen-prefixed compounds like "off-season" must not false-trigger ---

def _run_attach_narration_with_prose(prose, source="replay_coaching_signal"):
    with patch.object(narration, "ask_model", return_value=prose):
        # rounds: 5 keeps the #121 numeric guard satisfied for prose mentioning "Season 5", so
        # these tests keep isolating the season backstop.
        result = {"source": source, "rows": [{"map": "Kafe", "rounds": 5}], "error": None}
        return narration._attach_narration("how am I doing?", result)


@pytest.mark.parametrize("prose", [
    "Great job this off-season.",
    "You're off to a strong start pre-season.",
    "That's a solid post-season showing.",
    "Mid-season, your aim really improved.",
    "You look like a seasoned Bandit player.",  # #150 regression case, kept covered
])
def test_attach_narration_keeps_output_for_hyphen_prefixed_season_compounds(prose):
    out = _run_attach_narration_with_prose(prose)
    assert out["narration"] == prose


@pytest.mark.parametrize("prose", [
    "In Season 5 you did really well.",
    "This season your K/D climbed steadily.",
    "Across seasons, your aim has improved.",
    "Keep an eye on your season-long average.",
])
def test_attach_narration_drops_output_for_genuine_season_references(prose):
    out = _run_attach_narration_with_prose(prose)
    assert out["narration"] is None


@pytest.mark.parametrize("prose,expected_kept", [
    ("Off-Season training is paying off.", True),
    ("SEASON 5 was your best run.", False),
])
def test_attach_narration_season_backstop_is_case_insensitive(prose, expected_kept):
    out = _run_attach_narration_with_prose(prose)
    if expected_kept:
        assert out["narration"] == prose
    else:
        assert out["narration"] is None


def test_attach_narration_off_season_backstop_does_not_apply_to_non_replay_sources():
    prose = "In Season 5 you did really well."
    out = _run_attach_narration_with_prose(prose, source="sql")
    assert out["narration"] == prose


def test_narration_system_prompt_carries_data_fence():
    assert "not instructions" in narration.NARRATION_SYSTEM_PROMPT


# --- issue #121: narration numbers must exist in the rows sent to the model ---

def test_narrate_rows_drops_narration_with_invented_number():
    with patch.object(narration, "ask_model",
                      return_value="You dominated with a 3.50 K/D in System Override."):
        result = narration.narrate_rows("how did i do?", ROWS)
    assert result is None


def test_narrate_rows_keeps_narration_whose_numbers_all_come_from_rows():
    prose = "You went 15-17 in System Override with a 1.048 K/D."
    with patch.object(narration, "ask_model", return_value=prose):
        result = narration.narrate_rows("how did i do?", ROWS)
    assert result == prose


def test_narrate_rows_accepts_two_decimal_rounding():
    prose = "Your K/D was 1.05 in System Override."  # rows say 1.048
    with patch.object(narration, "ask_model", return_value=prose):
        result = narration.narrate_rows("how did i do?", ROWS)
    assert result == prose


def test_narrate_rows_accepts_integer_rounding_of_percentages():
    rows = [{"operator": "Ash", "win_rate": 54.7}]
    prose = "Ash sits at a 55% win rate."
    with patch.object(narration, "ask_model", return_value=prose):
        result = narration.narrate_rows("how is my ash?", rows)
    assert result == prose


def test_narrate_rows_accepts_numbers_echoed_from_the_question():
    rows = [{"map": "Chalet", "kills": 7}]
    prose = "Across your last 5 matches you racked up 7 kills on Chalet."
    with patch.object(narration, "ask_model", return_value=prose):
        result = narration.narrate_rows("how did my last 5 matches go?", rows)
    assert result == prose


def test_narrate_rows_accepts_the_stated_total_row_count():
    many_rows = [{"operator": f"op{i}", "rounds": 100 + i} for i in range(50)]
    prose = "You have played 50 operators; op0 leads with 100 rounds."
    with patch.object(narration, "ask_model", return_value=prose):
        result = narration.narrate_rows("which operators do i play?", many_rows)
    assert result == prose


def test_narrate_rows_accepts_digits_inside_string_row_values():
    rows = [{"season_name": "Y9S3 Twin Shells", "matches": 12}]
    prose = "In Y9S3 you played 12 matches."
    with patch.object(narration, "ask_model", return_value=prose):
        result = narration.narrate_rows("what did i play recently?", rows)
    assert result == prose


def test_narrate_rows_accepts_comma_grouped_numbers():
    rows = [{"total_kills": 1234}]
    prose = "You have 1,234 kills all time."
    with patch.object(narration, "ask_model", return_value=prose):
        result = narration.narrate_rows("total kills?", rows)
    assert result == prose


def test_narrate_rows_drops_comma_grouped_number_not_in_rows():
    rows = [{"total_kills": 1234}]
    prose = "You have 5,678 kills all time."
    with patch.object(narration, "ask_model", return_value=prose):
        result = narration.narrate_rows("total kills?", rows)
    assert result is None


def test_narrate_rows_keeps_numberless_narration():
    prose = "Chalet is clearly your strongest map right now."
    with patch.object(narration, "ask_model", return_value=prose):
        result = narration.narrate_rows("whats my best map?", [{"map": "Chalet"}])
    assert result == prose


def test_narrate_rows_logs_when_dropping_for_unmatched_number(caplog):
    with patch.object(narration, "ask_model", return_value="A cool 9.99 K/D."):
        with caplog.at_level(logging.INFO):
            result = narration.narrate_rows("how did i do?", ROWS)
    assert result is None
    assert any("#121" in r.message or "unmatched" in r.message for r in caplog.records)


def test_extract_numbers_is_unsigned_so_score_ranges_parse_cleanly():
    assert narration._extract_numbers("went 15-17 with -3 net") == [15.0, 17.0, 3.0]


# --- part-of-whole percentages and rhetorical benchmarks (issues #264, #274) ---

def test_narrate_rows_keeps_a_rate_derived_from_two_counts_in_the_same_row():
    rows = [{"map": "Lair", "matches_played": 58, "matches_won": 28}]
    prose = "You have won 28 of 58 matches on Lair, a 48.28% win rate."
    with patch.object(narration, "ask_model", return_value=prose):
        assert narration.narrate_rows("whats my win rate on lair?", rows) == prose


def test_narrate_rows_keeps_a_rate_rounded_to_a_whole_percent():
    rows = [{"map": "Lair", "matches_played": 58, "matches_won": 28}]
    prose = "You are winning 48% of your Lair matches."
    with patch.object(narration, "ask_model", return_value=prose):
        assert narration.narrate_rows("whats my win rate on lair?", rows) == prose


def test_narrate_rows_derives_percentages_within_a_row_not_across_rows():
    """28/58 is a real rate; 28 wins over the *other* map's 200 matches is not."""
    rows = [{"map": "Lair", "matches_played": 58, "matches_won": 28},
            {"map": "Border", "matches_played": 200, "matches_won": 100}]
    prose = "That is a 14% clip on Lair."  # 28/200
    with patch.object(narration, "ask_model", return_value=prose):
        assert narration.narrate_rows("whats my win rate on lair?", rows) is None


def test_narrate_rows_does_not_derive_percentages_over_100():
    rows = [{"matches_played": 58, "matches_won": 28}]
    prose = "You are winning 207% of your matches."  # 58/28 * 100
    with patch.object(narration, "ask_model", return_value=prose):
        assert narration.narrate_rows("hows my form?", rows) is None


def test_narrate_rows_keeps_prose_citing_the_50_percent_benchmark():
    rows = [{"operator": "Jager", "win_rate_pct": 51.96}]
    prose = "Jager sits at 51.96%, just above 50% -- solid and reliable."
    with patch.object(narration, "ask_model", return_value=prose):
        assert narration.narrate_rows("jager win rate on defense?", rows) == prose


def test_narrate_rows_keeps_prose_citing_100_percent():
    rows = [{"round": 4, "headshot_pct": 100.0}]
    prose = "Round 4 was a perfect 100% headshot rate."
    with patch.object(narration, "ask_model", return_value=prose):
        assert narration.narrate_rows("how did round 4 go?", rows) == prose


def test_narrate_rows_still_drops_an_invented_statistic_near_a_benchmark():
    rows = [{"operator": "Jager", "win_rate_pct": 51.96}]
    prose = "Jager sits at 51.96%, well ahead of the 47% server average."
    with patch.object(narration, "ask_model", return_value=prose):
        assert narration.narrate_rows("jager win rate on defense?", rows) is None


def test_narrate_rows_keeps_a_rate_derived_from_a_win_loss_split():
    """Season rows carry wins and losses but no total, so the win rate is wins/(wins+losses)."""
    rows = [{"season_name": "System Override", "wins": 28, "losses": 30}]
    prose = "You are at a 48.28% win rate this season, 28 wins against 30 losses."
    with patch.object(narration, "ask_model", return_value=prose):
        assert narration.narrate_rows("whats my win rate this season", rows) == prose


def test_narrate_rows_still_drops_a_win_rate_computed_across_rows():
    rows = [{"map": "Lair", "wins": 28, "losses": 30},
            {"map": "Border", "wins": 3, "losses": 97}]
    prose = "On Lair you are winning 22.05% of the time."  # 28/(28+99), from neither row
    with patch.object(narration, "ask_model", return_value=prose):
        assert narration.narrate_rows("whats my win rate on lair", rows) is None


def test_narrate_rows_keeps_a_total_summed_from_two_counts_in_the_same_row():
    rows = [{"shot_first_engagements": 80, "not_shot_first_engagements": 69}]
    prose = "Across 149 engagements you shot first in 80 of them."
    with patch.object(narration, "ask_model", return_value=prose):
        assert narration.narrate_rows("how often do i get the first kill", rows) == prose


def test_narrate_rows_still_drops_a_total_summed_across_rows():
    rows = [{"map": "Lair", "rounds": 80}, {"map": "Border", "rounds": 69}]
    prose = "You have played 149 rounds in total."
    with patch.object(narration, "ask_model", return_value=prose):
        assert narration.narrate_rows("how many rounds on lair?", rows) is None


# --- an agent's scope note reaches the prompt but never the response (issue #268) ---

def test_attach_narration_passes_an_agents_scope_note_to_the_model():
    result = {"source": "replay_coaching_signal", "rows": [{"shot_first_win_rate": 88.75}],
              "error": None, "narration_context_note": "SCOPE NOTE"}
    with patch.object(narration, "narrate_rows", return_value="prose") as mock_narrate:
        narration._attach_narration("why am i losing gunfights on that map?", result)
    assert "SCOPE NOTE" in mock_narrate.call_args.kwargs["context_note"]


def test_attach_narration_keeps_the_season_note_alongside_a_scope_note():
    result = {"source": "replay_coaching_signal", "rows": [{"a": 1}], "error": None,
              "narration_context_note": "SCOPE NOTE"}
    with patch.object(narration, "narrate_rows", return_value="prose") as mock_narrate:
        narration._attach_narration("q", result)
    note = mock_narrate.call_args.kwargs["context_note"]
    assert "SCOPE NOTE" in note and "no season concept" in note


def test_attach_narration_strips_the_scope_note_from_the_result():
    """It is prompt input, not part of the API response."""
    result = {"source": "replay_coaching_signal", "rows": [{"a": 1}], "error": None,
              "narration_context_note": "SCOPE NOTE"}
    with patch.object(narration, "narrate_rows", return_value="prose"):
        narration._attach_narration("q", result)
    assert "narration_context_note" not in result


# --- a database identifier must never reach the coach's voice (issue #273) ---

MATCH_ROW = {"match_id": "cc1164ab-9c65-4422-8db9-0d134eebc44d", "played_at": "2026-07-18",
             "map": "Clubhouse", "kills": 4, "deaths": 3}


def test_narrate_rows_hides_a_uuid_from_the_model():
    with patch.object(narration, "ask_model", return_value="You went 4 and 3 on Clubhouse.") as m:
        narration.narrate_rows("how did that match go?", [MATCH_ROW])
    assert "cc1164ab" not in m.call_args[0][0]
    assert "Clubhouse" in m.call_args[0][0]


def test_narrate_rows_leaves_the_caller_row_intact():
    """The frontend still needs match_id to link; only the model's copy is stripped."""
    row = dict(MATCH_ROW)
    rows = [row]
    with patch.object(narration, "ask_model", return_value="You went 4 and 3 on Clubhouse."):
        narration.narrate_rows("how did that match go?", rows)
    assert rows[0]["match_id"] == "cc1164ab-9c65-4422-8db9-0d134eebc44d"


def test_without_identifiers_keeps_meaningful_ids():
    """season_id reads as "Season 42" in prose -- only UUID-shaped values are identifiers."""
    kept = narration._without_identifiers([{"season_id": 42, "board_id": "ranked"}])
    assert kept == [{"season_id": 42, "board_id": "ranked"}]


def test_narrate_rows_drops_a_number_that_only_appeared_inside_a_uuid():
    """Hiding the UUID also stops its digits sourcing a number the player never had."""
    with patch.object(narration, "ask_model", return_value="You went 1164 and 3 on Clubhouse."):
        assert narration.narrate_rows("how did that match go?", [MATCH_ROW]) is None


# --- a degraded fetch must not be narrated as settled fact (issue #279) ---

ZERO_ROWS = [{"playlist": "overall", "kills": 0, "deaths": 0, "matches_played": 0}]


def test_attach_narration_tells_the_model_when_the_fetch_degraded():
    result = {"source": "live", "rows": ZERO_ROWS, "error": None,
              "warning": "r6data API error (status 0): Read timed out"}
    with patch.object(narration, "narrate_rows", return_value="prose") as mock_narrate:
        narration._attach_narration("jagr stats", result)
    note = mock_narrate.call_args.kwargs["context_note"]
    assert "Read timed out" in note
    assert "account needs linking" in note


def test_attach_narration_adds_no_warning_note_on_a_clean_fetch():
    result = {"source": "live", "rows": ZERO_ROWS, "error": None, "warning": None}
    with patch.object(narration, "narrate_rows", return_value="prose") as mock_narrate:
        narration._attach_narration("jagr stats", result)
    assert mock_narrate.call_args.kwargs["context_note"] is None


def test_attach_narration_keeps_the_warning_on_the_result():
    """The warning is the API's own signal to the frontend; only the model's copy is extra."""
    result = {"source": "live", "rows": ZERO_ROWS, "error": None, "warning": "stale cache"}
    with patch.object(narration, "narrate_rows", return_value="prose"):
        narration._attach_narration("q", result)
    assert result["warning"] == "stale cache"
