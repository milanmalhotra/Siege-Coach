"""db/setup_agent_role.py provisions the SELECT-only role for LLM SQL (#24).
All DB access is mocked -- these tests only pin the script's SQL and guards."""
from unittest.mock import MagicMock, patch

import pytest

import setup_agent_role


def _admin_conn(role_exists: bool):
    """A mock admin connection whose cursor answers the script's two lookups:
    current_database() -> 'siege_coach', pg_roles existence -> role_exists."""
    cursor = MagicMock()
    cursor.fetchone.side_effect = [("siege_coach",), ((1,) if role_exists else None)]
    conn = MagicMock()
    conn.cursor.return_value = cursor
    return conn, cursor


def _executed_sql(cursor):
    return [str(call.args[0]) for call in cursor.execute.call_args_list]


def test_exits_when_agent_url_missing(monkeypatch):
    monkeypatch.delenv("AGENT_DATABASE_URL", raising=False)
    with pytest.raises(SystemExit):
        setup_agent_role.main()


def test_exits_when_url_lacks_credentials(monkeypatch):
    monkeypatch.setenv("AGENT_DATABASE_URL", "postgresql://localhost/siege_coach")
    with pytest.raises(SystemExit):
        setup_agent_role.main()


def test_creates_role_and_grants_select_when_missing(monkeypatch):
    monkeypatch.setenv("AGENT_DATABASE_URL", "postgresql://siege_agent_ro:pw@localhost/siege_coach")
    conn, cursor = _admin_conn(role_exists=False)
    with patch.object(setup_agent_role.psycopg2, "connect", return_value=conn):
        setup_agent_role.main()
    executed = " || ".join(_executed_sql(cursor))
    assert "CREATE ROLE" in executed
    assert "ALTER ROLE" not in executed
    assert "GRANT CONNECT ON DATABASE" in executed
    assert "GRANT USAGE ON SCHEMA public" in executed
    assert "REVOKE ALL ON ALL TABLES IN SCHEMA public" in executed
    assert "ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE SELECT ON TABLES" in executed
    assert "GRANT SELECT ON" in executed
    for table in setup_agent_role.AGENT_READABLE_TABLES:
        assert table in executed
    assert "replay_matches" not in executed
    assert "live_stats_cache" not in executed
    assert "GRANT SELECT ON ALL TABLES IN SCHEMA public" not in executed
    assert "GRANT SELECT ON TABLES" not in executed  # the old ALTER DEFAULT PRIVILEGES grant
    assert conn.autocommit is True


def test_updates_password_when_role_exists(monkeypatch):
    monkeypatch.setenv("AGENT_DATABASE_URL", "postgresql://siege_agent_ro:newpw@localhost/siege_coach")
    conn, cursor = _admin_conn(role_exists=True)
    with patch.object(setup_agent_role.psycopg2, "connect", return_value=conn):
        setup_agent_role.main()
    executed = " || ".join(_executed_sql(cursor))
    assert "ALTER ROLE" in executed
    assert "CREATE ROLE" not in executed
