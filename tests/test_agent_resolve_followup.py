from unittest.mock import patch

import siege_coach_backend.agent as agent


def test_resolve_followup_returns_question_unchanged_when_history_empty():
    with patch.object(agent, "ask_model") as mock_ask_model:
        result = agent.resolve_followup([], "What's my K/D on Ash?")

    assert result == "What's my K/D on Ash?"
    mock_ask_model.assert_not_called()


def test_resolve_followup_rewrites_using_history():
    history = [{"question": "What's my K/D on Ash?", "answer": "Your K/D on Ash is 1.2."}]
    with patch.object(
        agent, "ask_model", return_value="What's my K/D on Ash on defense?"
    ) as mock_ask_model:
        result = agent.resolve_followup(history, "What about on defense?")

    assert result == "What's my K/D on Ash on defense?"
    mock_ask_model.assert_called_once()
    prompt_arg = mock_ask_model.call_args[0][0]
    assert "What's my K/D on Ash?" in prompt_arg
    assert "What about on defense?" in prompt_arg


def test_resolve_followup_falls_back_to_original_question_on_failure():
    history = [{"question": "Q1", "answer": "A1"}]
    with patch.object(agent, "ask_model", side_effect=RuntimeError("API down")):
        result = agent.resolve_followup(history, "What about on defense?")

    assert result == "What about on defense?"


def test_resolve_followup_falls_back_when_model_returns_empty_string():
    history = [{"question": "Q1", "answer": "A1"}]
    with patch.object(agent, "ask_model", return_value="   "):
        result = agent.resolve_followup(history, "What about on defense?")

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
        agent, "ask_model",
        return_value="I don't have access to your game history or performance data.",
    ):
        result = agent.resolve_followup(history, "how did i perform in my last couple games?")

    assert result == "how did i perform in my last couple games?"
