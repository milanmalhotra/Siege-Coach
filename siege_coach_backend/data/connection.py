"""Single source of truth for Postgres connections -- was 9 byte-identical get_conn()
copies scattered across agent/, db/, and eval/ (issue #28)."""
import logging
import os

import psycopg2

logger = logging.getLogger(__name__)


def get_conn():
    url = os.getenv("DATABASE_URL", "postgresql://localhost/siege_coach")
    return psycopg2.connect(url)


AGENT_CONN_OPTIONS = "-c statement_timeout=15000 -c default_transaction_read_only=on"
_warned_missing_agent_url = False


def get_agent_conn():
    """Connection used ONLY for LLM-generated SQL (issue #24). Connects as the
    SELECT-only role from AGENT_DATABASE_URL when configured (falls back to
    DATABASE_URL with a one-time warning so a fresh clone still works), and
    always applies a 15s statement timeout plus read-only transaction mode via
    connection options, so both are active before the first query runs. The
    session settings are only trustworthy because run_query() opens a fresh
    connection per statement and executes exactly one statement on it -- do
    not pool or reuse this connection."""
    global _warned_missing_agent_url
    url = os.getenv("AGENT_DATABASE_URL")
    if not url:
        if not _warned_missing_agent_url:
            logger.warning(
                "AGENT_DATABASE_URL is not set -- LLM-generated SQL is running "
                "without the read-only role (run db/setup_agent_role.py to add "
                "it); the statement timeout and read-only transaction mode "
                "still apply."
            )
            _warned_missing_agent_url = True
        url = os.getenv("DATABASE_URL", "postgresql://localhost/siege_coach")
    return psycopg2.connect(url, options=AGENT_CONN_OPTIONS)
