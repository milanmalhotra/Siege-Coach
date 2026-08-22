"""Backend logging (#25): logging_config setup, swallow-point instrumentation, and the
per-answer() timing summary line. Representative coverage per module, not per site --
see docs/superpowers/specs/2026-07-11-logging-design.md."""
import logging
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

import siege_coach_backend.config.logging_config as logging_config
import siege_coach_backend.dispatch as dispatch
import siege_coach_backend.agents.evaluation_flow as evaluation_flow
import siege_coach_backend.agents.live as live
import siege_coach_backend.data.replay_ingest as replay_ingest
import siege_coach_backend.router as router
import siege_coach_backend.server as server
import siege_coach_backend.data.live_stats as live_stats
import siege_coach_backend.clients.r6data_client as live_client


# --- logging_config ---------------------------------------------------------

def test_configure_logging_sets_level_from_env(monkeypatch):
    monkeypatch.setenv("LOG_LEVEL", "DEBUG")
    monkeypatch.setattr(logging_config, "_configured", False)
    root = logging.getLogger()
    original_level = root.level
    original_handlers = root.handlers[:]
    try:
        logging_config.configure_logging()
        assert root.level == logging.DEBUG
    finally:
        root.setLevel(original_level)
        root.handlers[:] = original_handlers


def test_configure_logging_is_idempotent(monkeypatch):
    monkeypatch.delenv("LOG_LEVEL", raising=False)
    monkeypatch.setattr(logging_config, "_configured", False)
    root = logging.getLogger()
    original_level = root.level
    original_handlers = root.handlers[:]
    try:
        logging_config.configure_logging()
        handlers_after_first = len(root.handlers)
        logging_config.configure_logging()
        assert len(root.handlers) == handlers_after_first
    finally:
        root.setLevel(original_level)
        root.handlers[:] = original_handlers


# --- dispatch.py --------------------------------------------------------------

def test_fetch_operator_roles_logs_exception_on_db_error(caplog, monkeypatch):
    def raise_db_error():
        raise Exception("DB down")
    monkeypatch.setattr(evaluation_flow, "get_conn", raise_db_error)

    with caplog.at_level(logging.ERROR):
        result = evaluation_flow._fetch_operator_roles(["Ash"])

    assert result == {}
    assert any("_fetch_operator_roles" in r.message for r in caplog.records)
    assert any(r.levelno == logging.ERROR for r in caplog.records)


def test_shape_live_rows_logs_warning_with_parse_error_detail(caplog):
    rows = [{"a": 1}, {"a": 2}]
    with patch.object(live, "ask_model", return_value="not json"):
        with caplog.at_level(logging.WARNING):
            result = live.shape_live_rows("question", rows)

    assert result == rows
    assert any("shape_live_rows" in r.message for r in caplog.records)
    assert any("Expecting value" in r.message for r in caplog.records)
    assert any(r.levelno == logging.WARNING for r in caplog.records)


# --- answer() summary line ---------------------------------------------------

def test_answer_logs_summary_line_for_sql_source(caplog):
    fake_classification = {"intent": "historical"}
    with patch.object(dispatch, "classify_intent", return_value=fake_classification), \
         patch.object(dispatch, "get_schema_context", return_value="schema"), \
         patch.object(dispatch, "ask_model", return_value="SELECT 1 FROM maps;"), \
         patch.object(dispatch, "run_query", return_value=[{"x": 1}]):
        with caplog.at_level(logging.INFO):
            result = dispatch.answer("How many rounds?", narrate=False)

    assert result["source"] == "sql"
    summary_lines = [r.message for r in caplog.records if r.message.startswith("answer ")]
    assert len(summary_lines) == 1
    line = summary_lines[0]
    assert "intent=historical" in line
    assert "source=sql" in line
    assert "retries=0" in line
    assert "classify_ms=" in line
    assert "fetch_ms=" in line
    assert "total_ms=" in line


def test_answer_logs_summary_line_for_out_of_scope_source(caplog):
    fake_classification = {"intent": "out_of_scope"}
    with patch.object(dispatch, "classify_intent", return_value=fake_classification):
        with caplog.at_level(logging.INFO):
            result = dispatch.answer("What's the weather?")

    assert result["source"] == "out_of_scope"
    summary_lines = [r.message for r in caplog.records if r.message.startswith("answer ")]
    assert len(summary_lines) == 1
    line = summary_lines[0]
    assert "intent=out_of_scope" in line
    assert "source=out_of_scope" in line
    assert "classify_ms=" in line
    assert "total_ms=" in line


# --- replay_ingest.py ---------------------------------------------------------

def test_get_coaching_signals_logs_exception_on_db_error(caplog, monkeypatch):
    def raise_db_error():
        raise Exception("DB down")
    monkeypatch.setattr(replay_ingest, "get_conn", raise_db_error)

    with caplog.at_level(logging.ERROR):
        result = replay_ingest.get_coaching_signals("AnyUser")

    assert result is None
    assert any("get_coaching_signals" in r.message for r in caplog.records)
    assert any(r.levelno == logging.ERROR for r in caplog.records)


def test_sync_replays_with_progress_report_logs_warning_with_exception_detail(caplog, tmp_path):
    def boom(progress):
        raise RuntimeError("callback exploded")

    with caplog.at_level(logging.WARNING):
        replay_ingest.sync_replays_with_progress(str(tmp_path), boom)

    assert any("callback exploded" in r.message for r in caplog.records)
    assert any(r.levelno == logging.WARNING for r in caplog.records)


# --- server.py ----------------------------------------------------------------

def test_setup_logs_warning_on_gamertag_validation_failure(caplog, monkeypatch, tmp_path):
    def boom(u, p, s):
        raise RuntimeError("api down")
    monkeypatch.setattr(server.live_stats, "get_live_stats", boom)

    client = TestClient(server.app)
    with caplog.at_level(logging.WARNING):
        response = client.post("/api/setup", json={"gamertag": "x", "replay_dir": ""})

    assert response.status_code == 200
    assert response.json()["ok"] is False
    assert any("gamertag" in r.message.lower() for r in caplog.records)
    assert any("api down" in r.message for r in caplog.records)
    # Issue #42: this is a deliberately traceback-free warning -- a validation failure is an
    # expected outcome, not a defect. Without this assertion, someone adding exc_info=True to
    # the .warning() call would turn every bad gamertag into a stack trace and no test would
    # notice.
    warning_records = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert warning_records, "expected at least one WARNING record"
    assert all(r.exc_info is None for r in warning_records)


# --- router.py ------------------------------------------------------------

def test_classify_intent_logs_warning_on_unparseable_response(caplog):
    with patch.object(router, "ask_model", return_value="not json at all"):
        with caplog.at_level(logging.WARNING):
            result = router.classify_intent("What's my K/D?")

    assert result["intent"] == "historical"
    assert any("classify_intent" in r.message for r in caplog.records)
    assert any(r.levelno == logging.WARNING for r in caplog.records)
    # Issue #42: an unparseable classifier response degrades to the historical path by design,
    # so it warns without a traceback. Pin that so a future exc_info=True can't slip in.
    warning_records = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert all(r.exc_info is None for r in warning_records)


# --- live_stats.py --------------------------------------------------------

def test_get_live_stats_logs_exception_on_api_error(caplog, monkeypatch):
    monkeypatch.setattr(live_stats, "_get_cached", lambda u, p, s: None)
    monkeypatch.setattr(live_stats.live_budget, "try_reserve_call", lambda now=None: True)

    def raise_api_error(u, p):
        raise live_client.R6DataAPIError(500, "server error")
    monkeypatch.setitem(live_stats.FETCHERS, "account_info", raise_api_error)

    with caplog.at_level(logging.ERROR):
        result = live_stats.get_live_stats("SomePlayer", "uplay", "account_info")

    assert result["error"] is not None
    assert any("get_live_stats" in r.message for r in caplog.records)
    assert any(r.levelno == logging.ERROR for r in caplog.records)


# --- live_client.py --------------------------------------------------------

def test_request_logs_exception_on_network_error(caplog, monkeypatch):
    monkeypatch.setenv("R6DATA_API_KEY", "fake-key")

    def raise_network_error(*args, **kwargs):
        import requests
        raise requests.RequestException("connection refused")
    monkeypatch.setattr(live_client.requests, "get", raise_network_error)

    with caplog.at_level(logging.ERROR):
        with pytest.raises(live_client.R6DataAPIError):
            live_client._request(live_client.PROFILE_PATH, {"nameOnPlatform": "x", "platformType": "uplay"})

    assert any("_request" in r.message for r in caplog.records)
    assert any(r.levelno == logging.ERROR for r in caplog.records)
