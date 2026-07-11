"""Guardrails for LLM-generated SQL (issue #24): validate_generated_sql(),
get_agent_conn(), and run_query()'s wiring. No real DB connections are made."""
from unittest.mock import MagicMock, patch

import pytest

import siege_coach_backend.agent as agent


# --- validate_generated_sql -------------------------------------------------

@pytest.mark.parametrize("sql", [
    "SELECT * FROM operators;",
    "SELECT 1",                                   # no trailing semicolon
    "select name from maps;",                      # lowercase keyword
    "  \n SELECT 1;",                              # leading whitespace
    "WITH t AS (SELECT 1) SELECT * FROM t;",
    "with t as (select 1) select * from t",
])
def test_validate_accepts_single_select_or_with(sql):
    assert agent.validate_generated_sql(sql) is None


@pytest.mark.parametrize("sql", [
    "",
    "   \n  ",
    ";",
    "DROP TABLE round_performance;",
    "UPDATE operators SET name = 'x';",
    "DELETE FROM maps;",
    "INSERT INTO maps (name) VALUES ('x');",
    "SET default_transaction_read_only = off;",
    "TRUNCATE round_performance;",
    "SELECT 1; SELECT 2;",                         # two statements
    "SELECT 1; DROP TABLE maps;",                  # piggybacked write
    "EXPLAIN SELECT 1;",                           # not SELECT/WITH
])
def test_validate_rejects_non_single_select(sql):
    with pytest.raises(ValueError):
        agent.validate_generated_sql(sql)


def test_rejection_message_names_the_guardrail():
    with pytest.raises(ValueError, match="single SELECT/WITH"):
        agent.validate_generated_sql("DROP TABLE maps;")


# --- run_query wiring --------------------------------------------------------

def test_run_query_rejects_before_opening_a_connection():
    with patch.object(agent, "get_agent_conn") as mock_conn_factory:
        with pytest.raises(ValueError):
            agent.run_query("DROP TABLE round_performance;")
    mock_conn_factory.assert_not_called()


def test_run_query_executes_accepted_sql_on_the_agent_conn():
    """Pins that accepted SQL executes via the guardrailed connection -- a revert to
    get_conn() must fail this test."""
    conn = MagicMock()
    conn.cursor.return_value.fetchall.return_value = []
    with patch.object(agent, "get_agent_conn", return_value=conn) as mock_conn_factory:
        agent.run_query("SELECT 1;")
    mock_conn_factory.assert_called_once()
    conn.cursor.return_value.execute.assert_called_once_with("SELECT 1;")
    conn.close.assert_called_once()


# --- get_agent_conn ----------------------------------------------------------

def test_agent_conn_uses_agent_url_with_guardrail_options(monkeypatch):
    monkeypatch.setenv("AGENT_DATABASE_URL", "postgresql://siege_agent_ro:pw@localhost/siege_coach")
    with patch.object(agent.psycopg2, "connect", return_value=MagicMock()) as mock_connect:
        agent.get_agent_conn()
    mock_connect.assert_called_once_with(
        "postgresql://siege_agent_ro:pw@localhost/siege_coach",
        options="-c statement_timeout=15000 -c default_transaction_read_only=on",
    )


def test_agent_conn_falls_back_to_database_url_with_options(monkeypatch):
    monkeypatch.delenv("AGENT_DATABASE_URL", raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql://localhost/siege_coach")
    monkeypatch.setattr(agent, "_warned_missing_agent_url", False)
    with patch.object(agent.psycopg2, "connect", return_value=MagicMock()) as mock_connect:
        agent.get_agent_conn()
    mock_connect.assert_called_once_with(
        "postgresql://localhost/siege_coach",
        options="-c statement_timeout=15000 -c default_transaction_read_only=on",
    )


def test_agent_conn_fallback_warns_exactly_once(monkeypatch, caplog):
    monkeypatch.delenv("AGENT_DATABASE_URL", raising=False)
    monkeypatch.setattr(agent, "_warned_missing_agent_url", False)
    with patch.object(agent.psycopg2, "connect", return_value=MagicMock()):
        with caplog.at_level("WARNING"):
            agent.get_agent_conn()
            agent.get_agent_conn()
    warnings = [r for r in caplog.records if "AGENT_DATABASE_URL" in r.message]
    assert len(warnings) == 1


def test_plain_get_conn_has_no_guardrail_options(monkeypatch):
    """Trusted internal queries must keep full privileges -- no options kwarg."""
    monkeypatch.setenv("DATABASE_URL", "postgresql://localhost/siege_coach")
    with patch.object(agent.psycopg2, "connect", return_value=MagicMock()) as mock_connect:
        agent.get_conn()
    mock_connect.assert_called_once_with("postgresql://localhost/siege_coach")
