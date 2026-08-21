"""Connection factories in siege_coach_backend/data/connection.py: get_conn() and
get_agent_conn() (issue #24 guardrails, consolidated into this module by issue #28). No
real DB connections are made."""
from unittest.mock import MagicMock, patch

import pytest

import siege_coach_backend.data.connection as connection


def test_agent_conn_uses_agent_url_with_guardrail_options(monkeypatch):
    monkeypatch.setenv("AGENT_DATABASE_URL", "postgresql://siege_agent_ro:pw@localhost/siege_coach")
    with patch.object(connection.psycopg2, "connect", return_value=MagicMock()) as mock_connect:
        connection.get_agent_conn()
    mock_connect.assert_called_once_with(
        "postgresql://siege_agent_ro:pw@localhost/siege_coach",
        options="-c statement_timeout=15000 -c default_transaction_read_only=on",
    )


def test_agent_conn_falls_back_to_database_url_with_options(monkeypatch):
    monkeypatch.delenv("AGENT_DATABASE_URL", raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql://localhost/siege_coach")
    monkeypatch.setattr(connection, "_warned_missing_agent_url", False)
    with patch.object(connection.psycopg2, "connect", return_value=MagicMock()) as mock_connect:
        connection.get_agent_conn()
    mock_connect.assert_called_once_with(
        "postgresql://localhost/siege_coach",
        options="-c statement_timeout=15000 -c default_transaction_read_only=on",
    )


def test_agent_conn_fallback_warns_exactly_once(monkeypatch, caplog):
    monkeypatch.delenv("AGENT_DATABASE_URL", raising=False)
    monkeypatch.setattr(connection, "_warned_missing_agent_url", False)
    with patch.object(connection.psycopg2, "connect", return_value=MagicMock()):
        with caplog.at_level("WARNING"):
            connection.get_agent_conn()
            connection.get_agent_conn()
    warnings = [r for r in caplog.records if "AGENT_DATABASE_URL" in r.message]
    assert len(warnings) == 1


def test_plain_get_conn_has_no_guardrail_options(monkeypatch):
    """Trusted internal queries must keep full privileges -- no options kwarg."""
    monkeypatch.setenv("DATABASE_URL", "postgresql://localhost/siege_coach")
    with patch.object(connection.psycopg2, "connect", return_value=MagicMock()) as mock_connect:
        connection.get_conn()
    mock_connect.assert_called_once_with("postgresql://localhost/siege_coach")


def test_numeric_reads_back_as_float_not_decimal():
    """A NUMERIC column that reaches JSON as a Decimal serializes as a string, which makes the
    frontend treat a rate column as non-numeric and chart a count instead."""
    assert connection._dec2float("55.24", None) == 55.24
    assert isinstance(connection._dec2float("55.24", None), float)
    assert connection._dec2float(None, None) is None
