"""Guardrails for LLM-generated SQL (issue #24): validate_generated_sql() and
run_query()'s wiring (including its use of get_agent_conn()). No real DB connections
are made. get_agent_conn()/get_conn()'s own behavior is tested in
tests/data/test_connection.py (issue #28)."""
from unittest.mock import MagicMock, patch

import pytest

import siege_coach_backend.agents.sql as sql


# --- validate_generated_sql -------------------------------------------------

@pytest.mark.parametrize("sql_text", [
    "SELECT * FROM operators;",
    "SELECT 1",                                   # no trailing semicolon
    "select name from maps;",                      # lowercase keyword
    "  \n SELECT 1;",                              # leading whitespace
    "WITH t AS (SELECT 1) SELECT * FROM t;",
    "with t as (select 1) select * from t",
])
def test_validate_accepts_single_select_or_with(sql_text):
    assert sql.validate_generated_sql(sql_text) is None


@pytest.mark.parametrize("sql_text", [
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
def test_validate_rejects_non_single_select(sql_text):
    with pytest.raises(ValueError):
        sql.validate_generated_sql(sql_text)


def test_rejection_message_names_the_guardrail():
    with pytest.raises(ValueError, match="single SELECT/WITH"):
        sql.validate_generated_sql("DROP TABLE maps;")


# --- run_query wiring --------------------------------------------------------

def test_run_query_rejects_before_opening_a_connection():
    with patch.object(sql, "get_agent_conn") as mock_conn_factory:
        with pytest.raises(ValueError):
            sql.run_query("DROP TABLE round_performance;")
    mock_conn_factory.assert_not_called()


def test_run_query_executes_accepted_sql_on_the_agent_conn():
    """Pins that accepted SQL executes via the guardrailed connection -- a revert to
    get_conn() must fail this test."""
    conn = MagicMock()
    conn.cursor.return_value.fetchmany.return_value = []
    with patch.object(sql, "get_agent_conn", return_value=conn) as mock_conn_factory:
        sql.run_query("SELECT 1;")
    mock_conn_factory.assert_called_once()
    conn.cursor.return_value.execute.assert_called_once_with("SELECT 1;")
    conn.cursor.return_value.fetchmany.assert_called_once_with(sql.MAX_RESULT_ROWS + 1)
    conn.close.assert_called_once()


def test_run_query_returns_rows_at_or_under_the_cap():
    conn = MagicMock()
    conn.cursor.return_value.fetchmany.return_value = [{"a": 1}, {"a": 2}]
    with patch.object(sql, "get_agent_conn", return_value=conn):
        rows = sql.run_query("SELECT 1;")
    assert rows == [{"a": 1}, {"a": 2}]


def test_run_query_raises_when_result_exceeds_the_cap():
    conn = MagicMock()
    conn.cursor.return_value.fetchmany.return_value = [
        {"a": i} for i in range(sql.MAX_RESULT_ROWS + 1)
    ]
    with patch.object(sql, "get_agent_conn", return_value=conn):
        with pytest.raises(ValueError, match="LIMIT"):
            sql.run_query("SELECT 1;")


def test_run_query_closes_connection_even_when_result_exceeds_the_cap():
    conn = MagicMock()
    conn.cursor.return_value.fetchmany.return_value = [
        {"a": i} for i in range(sql.MAX_RESULT_ROWS + 1)
    ]
    with patch.object(sql, "get_agent_conn", return_value=conn):
        with pytest.raises(ValueError):
            sql.run_query("SELECT 1;")
    conn.close.assert_called_once()
