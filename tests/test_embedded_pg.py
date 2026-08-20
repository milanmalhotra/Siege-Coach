"""Embedded Postgres lifecycle for the desktop sidecar. Unit tests mock the pg_ctl/initdb
calls; the integration test at the bottom runs the real bundled binaries when
scripts/fetch_postgres_binaries.py has been run, and is skipped otherwise."""
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import psycopg2
import pytest

import siege_coach_backend.embedded_pg as embedded_pg
import siege_coach_backend.winjob as winjob
from siege_coach_backend.desktop import pick_free_port


def _pg(tmp_path, **kw):
    return embedded_pg.EmbeddedPostgres(tmp_path / "bin", tmp_path / "pgdata", 54321,
                                        log_dir=tmp_path / "logs", **kw)


def _ok(stdout=""):
    return subprocess.CompletedProcess([], 0, stdout=stdout, stderr="")


def test_default_bin_dir_env_override_and_absent(tmp_path, monkeypatch):
    monkeypatch.setenv("SIEGE_COACH_PG_BIN", str(tmp_path / "nowhere"))
    assert embedded_pg.default_bin_dir() is None
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "pg_ctl.exe").write_bytes(b"")
    monkeypatch.setenv("SIEGE_COACH_PG_BIN", str(tmp_path / "bin"))
    assert embedded_pg.default_bin_dir() == tmp_path / "bin"


def test_urls_use_private_port(tmp_path):
    pg = _pg(tmp_path)
    assert pg.admin_url == "postgresql://postgres@127.0.0.1:54321/siege_coach"
    assert pg.agent_url.startswith("postgresql://siege_agent_ro:")
    assert pg.agent_url.endswith("@127.0.0.1:54321/siege_coach")


def test_ensure_initdb_skips_existing_cluster(tmp_path):
    pg = _pg(tmp_path)
    pg.data_dir.mkdir()
    (pg.data_dir / "PG_VERSION").write_text("17")
    with patch.object(pg, "_run") as run:
        assert pg.ensure_initdb() is False
    run.assert_not_called()
    assert pg.freshly_initialized is False


def test_ensure_initdb_runs_initdb_with_trust_auth(tmp_path):
    pg = _pg(tmp_path)
    with patch.object(pg, "_exe", side_effect=lambda n: f"{n}.exe"), \
         patch.object(pg, "_run", return_value=_ok()) as run:
        assert pg.ensure_initdb() is True
    args = run.call_args.args[0]
    assert args[0] == "initdb.exe" and "-A" in args and args[args.index("-A") + 1] == "trust"
    assert pg.freshly_initialized is True


def test_ensure_initdb_raises_on_failure(tmp_path):
    pg = _pg(tmp_path)
    failed = subprocess.CompletedProcess([], 1, stdout="", stderr="boom")
    with patch.object(pg, "_exe", side_effect=lambda n: f"{n}.exe"), patch.object(pg, "_run", return_value=failed):
        with pytest.raises(embedded_pg.EmbeddedPostgresError):
            pg.ensure_initdb()


def test_start_takes_over_an_orphaned_server(tmp_path):
    pg = _pg(tmp_path)
    pg.data_dir.mkdir()
    (pg.data_dir / "postmaster.pid").write_text("123")
    with patch.object(pg, "_exe", side_effect=lambda n: f"{n}.exe"), \
         patch.object(pg, "is_running", return_value=True), \
         patch.object(pg, "stop") as stop, \
         patch.object(pg, "_run", return_value=_ok()) as run, \
         patch.object(pg, "_wait_ready"):
        pg.start()
    stop.assert_called_once()
    args = run.call_args.args[0]
    assert args[:2] == ["pg_ctl.exe", "start"] and "-o" in args
    assert run.call_args.kwargs["output_file"] == tmp_path / "logs" / "pg_ctl.log"


def test_stop_is_noop_without_pid_file(tmp_path):
    pg = _pg(tmp_path)
    with patch.object(pg, "_run") as run:
        pg.stop()
    run.assert_not_called()


def test_bring_up_stops_server_when_provisioning_fails(tmp_path):
    pg = _pg(tmp_path)
    with patch.object(pg, "ensure_initdb"), patch.object(pg, "start"), \
         patch.object(pg, "ensure_database", side_effect=RuntimeError("no db")), \
         patch.object(pg, "stop") as stop:
        with pytest.raises(RuntimeError):
            pg.bring_up()
    stop.assert_called_once()


def test_provision_agent_role_restores_env(tmp_path, monkeypatch):
    pg = _pg(tmp_path)
    monkeypatch.setenv("DATABASE_URL", "postgresql://dev/db")
    monkeypatch.delenv("AGENT_DATABASE_URL", raising=False)
    seen = {}

    def fake_run_path(path, run_name):
        import os
        seen["db"], seen["agent"] = os.environ["DATABASE_URL"], os.environ["AGENT_DATABASE_URL"]

    with patch.object(embedded_pg.runpy, "run_path", side_effect=fake_run_path):
        pg.provision_agent_role()
    import os
    assert seen == {"db": pg.admin_url, "agent": pg.agent_url}
    assert os.environ["DATABASE_URL"] == "postgresql://dev/db"
    assert "AGENT_DATABASE_URL" not in os.environ


@pytest.mark.skipif(sys.platform != "win32", reason="Windows job objects")
def test_winjob_assigns_current_process_once():
    assert winjob.assign_self_to_kill_on_close_job() is True
    assert winjob.assign_self_to_kill_on_close_job() is True  # idempotent


@pytest.mark.skipif(embedded_pg.default_bin_dir() is None,
                    reason="run scripts/fetch_postgres_binaries.py to enable")
def test_real_bring_up_schema_and_agent_role(tmp_path):
    pg = embedded_pg.EmbeddedPostgres(embedded_pg.default_bin_dir(), tmp_path / "pgdata",
                                      pick_free_port(), log_dir=tmp_path / "logs")
    pg.bring_up()
    try:
        assert pg.freshly_initialized is True
        conn = psycopg2.connect(pg.agent_url)
        try:
            cur = conn.cursor()
            cur.execute("SELECT count(*) FROM operators")
            assert cur.fetchone() == (0,)
            with pytest.raises(psycopg2.errors.InsufficientPrivilege):
                cur.execute("SELECT count(*) FROM schema_embeddings")
        finally:
            conn.close()
        assert pg.is_running() is True
    finally:
        pg.stop()
    assert pg.is_running() is False
