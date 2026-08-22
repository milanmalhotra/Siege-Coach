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


# --- an aggregate whose filters match nothing comes back all-NULL, not empty (issue #270) ---

def test_all_values_null_detects_a_filter_that_matched_nothing():
    assert sql.all_values_null([{"attacker_win_rate_pct": None, "defender_win_rate_pct": None}])


def test_all_values_null_is_false_for_a_row_with_any_real_value():
    assert not sql.all_values_null([{"map": "Kafe Dostoyevsky", "win_rate_pct": None}])


def test_all_values_null_is_false_for_a_genuinely_empty_result():
    """Zero rows is the caller's existing empty case, not this one."""
    assert not sql.all_values_null([])


def test_all_values_null_needs_every_row_null():
    assert not sql.all_values_null([{"a": None}, {"a": 3}])


# --- a SELECT with no relation behind it is a refusal, not a result (issue #312) ---

@pytest.mark.parametrize("sql_text", [
    "SELECT 'No headshot data available in the schema' AS note;",
    "select 'the dataset does not track headshots' as result",
    "SELECT 1;",
    "SELECT NULL AS headshot_pct;",
])
def test_selects_only_literals_flags_a_query_with_nothing_to_read(sql_text):
    assert sql.selects_only_literals(sql_text)


@pytest.mark.parametrize("sql_text", [
    "SELECT * FROM operators;",
    "WITH t AS (SELECT count(*) AS n FROM maps) SELECT n FROM t;",
    "SELECT (SELECT count(*) FROM maps) AS map_count;",
    "There is no headshot column in the schema.",   # prose is validate_generated_sql's case
    "",
])
def test_selects_only_literals_leaves_a_real_query_and_non_queries_alone(sql_text):
    assert not sql.selects_only_literals(sql_text)


def test_selects_only_literals_ignores_the_word_from_inside_a_literal():
    """A refusal sentence often contains "from", which would otherwise pass it off as a read."""
    assert sql.selects_only_literals("SELECT 'no headshot data from this dataset' AS note;")


def test_prose_rejection_is_its_own_exception_type():
    """The retry loop still catches it as a ValueError, but a prose response has to be
    distinguishable from a database failure to be counted."""
    with pytest.raises(sql.NonSqlResponse):
        sql.validate_generated_sql("There is no headshot column in the schema.")
    assert issubclass(sql.NonSqlResponse, ValueError)


# --- generated column aliases must not turn a rate into a percentage (issue #301) ---

def test_system_prompt_reserves_percent_aliases_for_proportions():
    """The frontend formats by column-name convention, so a per-round rate aliased _pct is
    rendered with a % sign: 0.82 kills per round reads as 82%."""
    prompt = sql.SYSTEM_PROMPT
    assert "_pct" in prompt
    assert "proportion" in prompt
    assert "_per_round" in prompt
