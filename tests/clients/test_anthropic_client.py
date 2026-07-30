"""
Unit tests for siege_coach_backend/clients/anthropic_client.py -- the single-door Anthropic wrapper.
Every test mocks the client; no real API call is ever made.
"""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

import siege_coach_backend.clients.anthropic_client as model


def _fake_response(text="hello", input_tokens=10, output_tokens=5,
                    cache_creation_input_tokens=0, cache_read_input_tokens=0):
    return SimpleNamespace(
        content=[SimpleNamespace(text=text)],
        usage=SimpleNamespace(input_tokens=input_tokens, output_tokens=output_tokens,
                               cache_creation_input_tokens=cache_creation_input_tokens,
                               cache_read_input_tokens=cache_read_input_tokens),
    )


@pytest.fixture
def mock_client():
    client = MagicMock()
    client.messages.create.return_value = _fake_response()
    with patch.object(model, "_get_client", return_value=client):
        model.reset_usage()
        yield client
        model.reset_usage()


def test_default_call_uses_temperature_zero_and_default_model(mock_client):
    model.ask_model("a question")
    kwargs = mock_client.messages.create.call_args.kwargs
    assert kwargs["temperature"] == 0.0
    assert kwargs["model"] == model.DEFAULT_MODEL
    assert kwargs["max_tokens"] == 2048
    assert "system" not in kwargs


def test_explicit_temperature_and_model_pass_through(mock_client):
    model.ask_model("a question", system="be brief", model="some-other-model",
                    temperature=1.0)
    kwargs = mock_client.messages.create.call_args.kwargs
    assert kwargs["temperature"] == 1.0
    assert kwargs["model"] == "some-other-model"
    assert kwargs["system"] == "be brief"


def test_cache_system_false_by_default_passes_plain_string(mock_client):
    model.ask_model("a question", system="be brief")
    kwargs = mock_client.messages.create.call_args.kwargs
    assert kwargs["system"] == "be brief"


def test_cache_system_true_wraps_system_with_ephemeral_cache_control(mock_client):
    model.ask_model("a question", system="be brief", cache_system=True)
    kwargs = mock_client.messages.create.call_args.kwargs
    assert kwargs["system"] == [
        {"type": "text", "text": "be brief", "cache_control": {"type": "ephemeral"}}
    ]


def test_cache_system_true_with_no_system_sends_no_system_kwarg(mock_client):
    model.ask_model("a question", cache_system=True)
    kwargs = mock_client.messages.create.call_args.kwargs
    assert "system" not in kwargs


def test_returns_first_content_block_text(mock_client):
    mock_client.messages.create.return_value = _fake_response(text="the answer")
    assert model.ask_model("q") == "the answer"


def test_client_constructed_with_retry_and_timeout_config():
    with patch.object(model.anthropic, "Anthropic") as mock_ctor, \
         patch.object(model, "_client", None):
        model._get_client()
        kwargs = mock_ctor.call_args.kwargs
        assert kwargs["max_retries"] == model.MAX_RETRIES
        assert kwargs["timeout"] == model.TIMEOUT_SECS


def test_usage_counters_accumulate_across_calls(mock_client):
    mock_client.messages.create.side_effect = [
        _fake_response(input_tokens=10, output_tokens=5,
                        cache_creation_input_tokens=200, cache_read_input_tokens=0),
        _fake_response(input_tokens=7, output_tokens=3,
                        cache_creation_input_tokens=0, cache_read_input_tokens=200),
    ]
    model.ask_model("q1")
    model.ask_model("q2")
    assert model.get_usage() == {
        "calls": 2, "input_tokens": 17, "output_tokens": 8,
        "cache_creation_input_tokens": 200, "cache_read_input_tokens": 200,
    }


def test_reset_usage_zeroes_counters(mock_client):
    model.ask_model("q")
    model.reset_usage()
    assert model.get_usage() == {
        "calls": 0, "input_tokens": 0, "output_tokens": 0,
        "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0,
    }


def test_get_usage_returns_a_copy(mock_client):
    model.ask_model("q")
    snapshot = model.get_usage()
    snapshot["calls"] = 999
    assert model.get_usage()["calls"] == 1


def test_failed_call_does_not_count(mock_client):
    mock_client.messages.create.side_effect = RuntimeError("boom")
    with pytest.raises(RuntimeError):
        model.ask_model("q")
    assert model.get_usage()["calls"] == 0
