import json
from unittest.mock import patch

import agent

ROWS = [
    {"season": 42, "season_name": "System Override", "matches_played": 32,
     "matches_won": 15, "matches_lost": 17, "kd_ratio": 1.048, "player": "greasyjam"},
    {"season": 41, "season_name": "Silent Hunt", "matches_played": 80,
     "matches_won": 44, "matches_lost": 36, "kd_ratio": 0.967, "player": "greasyjam"},
]


def test_narrate_rows_returns_model_prose():
    prose = "You went 15-17 in System Override with a 1.05 K/D, down from 44-36 in Silent Hunt."
    with patch.object(agent, "ask_model", return_value=prose) as mock_ask_model:
        result = agent.narrate_rows("how did i perform in my last couple games?", ROWS)

    assert result == prose
    mock_ask_model.assert_called_once()
    prompt_arg = mock_ask_model.call_args[0][0]
    assert "how did i perform in my last couple games?" in prompt_arg
    assert "System Override" in prompt_arg


def test_narrate_rows_returns_none_for_empty_rows_without_calling_model():
    with patch.object(agent, "ask_model") as mock_ask_model:
        result = agent.narrate_rows("any question", [])

    assert result is None
    mock_ask_model.assert_not_called()


def test_narrate_rows_returns_none_when_model_returns_empty_string():
    with patch.object(agent, "ask_model", return_value="   "):
        result = agent.narrate_rows("any question", ROWS)

    assert result is None


def test_narrate_rows_returns_none_when_model_output_too_long():
    with patch.object(agent, "ask_model", return_value="x" * 601):
        result = agent.narrate_rows("any question", ROWS)

    assert result is None


def test_narrate_rows_returns_none_when_model_raises():
    with patch.object(agent, "ask_model", side_effect=RuntimeError("API down")):
        result = agent.narrate_rows("any question", ROWS)

    assert result is None


def test_narrate_rows_caps_prompt_at_30_rows_and_mentions_total():
    many_rows = [{"operator": f"op{i}", "rounds": i} for i in range(50)]
    with patch.object(agent, "ask_model", return_value="Plenty of operators.") as mock_ask_model:
        result = agent.narrate_rows("which operators do i play?", many_rows)

    assert result == "Plenty of operators."
    prompt_arg = mock_ask_model.call_args[0][0]
    assert "op29" in prompt_arg      # 30th row (0-indexed) is included
    assert "op30" not in prompt_arg  # 31st row is not
    assert "50" in prompt_arg        # true total is stated for the model to mention
