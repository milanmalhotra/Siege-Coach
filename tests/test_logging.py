"""Backend logging (#25): logging_config setup, swallow-point instrumentation, and the
per-answer() timing summary line. Representative coverage per module, not per site --
see docs/superpowers/specs/2026-07-11-logging-design.md."""
import logging

import logging_config
import agent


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


# --- agent.py ----------------------------------------------------------------

def test_fetch_operator_roles_logs_exception_on_db_error(caplog, monkeypatch):
    def raise_db_error():
        raise Exception("DB down")
    monkeypatch.setattr(agent, "get_conn", raise_db_error)

    with caplog.at_level(logging.ERROR):
        result = agent._fetch_operator_roles(["Ash"])

    assert result == {}
    assert any("_fetch_operator_roles" in r.message for r in caplog.records)
    assert any(r.levelno == logging.ERROR for r in caplog.records)
