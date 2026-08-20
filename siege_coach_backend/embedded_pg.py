"""
Runs the bundled Postgres as a child of the desktop sidecar: initdb on first run, start on a
private loopback port, create the database, apply schema.sql and the read-only agent role,
stop cleanly on exit. No system Postgres install is involved.

Binaries come from scripts/fetch_postgres_binaries.py (zonky's trimmed EDB build: postgres,
initdb, pg_ctl only). Everything else this module needs it does through psycopg2.
"""

import logging
import os
import runpy
import subprocess
import time
from pathlib import Path
from typing import Optional

import psycopg2

logger = logging.getLogger(__name__)

SUPERUSER = "postgres"
DB_NAME = "siege_coach"
AGENT_ROLE = "siege_agent_ro"
AGENT_PASSWORD = "local-readonly"  # loopback-only server, trust auth; the role exists for least privilege, not secrecy
STARTUP_TIMEOUT_SECS = 60


class EmbeddedPostgresError(RuntimeError):
    pass


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def default_bin_dir() -> Optional[Path]:
    """SIEGE_COACH_PG_BIN, else the checkout's fetched binaries, else None (use a system
    Postgres via DATABASE_URL as before)."""
    configured = os.getenv("SIEGE_COACH_PG_BIN")
    candidate = Path(configured) if configured else _repo_root() / "siege_coach_desktop" / "resources" / "postgres" / "bin"
    return candidate if (candidate / "pg_ctl.exe").is_file() or (candidate / "pg_ctl").is_file() else None


class EmbeddedPostgres:
    def __init__(self, bin_dir: Path, data_dir: Path, port: int, log_dir: Optional[Path] = None,
                 schema_sql: Optional[Path] = None, agent_role_script: Optional[Path] = None):
        self.bin_dir = Path(bin_dir)
        self.data_dir = Path(data_dir)
        self.port = port
        self.log_dir = Path(log_dir) if log_dir else self.data_dir.parent / "logs"
        self.schema_sql = Path(schema_sql) if schema_sql else _repo_root() / "db" / "schema.sql"
        self.agent_role_script = Path(agent_role_script) if agent_role_script else _repo_root() / "db" / "setup_agent_role.py"
        self.freshly_initialized = False

    # ---- URLs ----

    @property
    def admin_url(self) -> str:
        return f"postgresql://{SUPERUSER}@127.0.0.1:{self.port}/{DB_NAME}"

    @property
    def agent_url(self) -> str:
        return f"postgresql://{AGENT_ROLE}:{AGENT_PASSWORD}@127.0.0.1:{self.port}/{DB_NAME}"

    def _maintenance_url(self) -> str:
        return f"postgresql://{SUPERUSER}@127.0.0.1:{self.port}/postgres"

    # ---- process control ----

    def _exe(self, name: str) -> str:
        for candidate in (self.bin_dir / f"{name}.exe", self.bin_dir / name):
            if candidate.is_file():
                return str(candidate)
        raise EmbeddedPostgresError(f"{name} not found in {self.bin_dir}")

    def _run(self, args: list, timeout: int = STARTUP_TIMEOUT_SECS,
             output_file: Optional[Path] = None) -> subprocess.CompletedProcess:
        """output_file: send stdout/stderr there instead of pipes. Required for `pg_ctl start`,
        whose postgres child inherits pipes and would keep them open for the server's whole
        life, so a piped run() never returns even though pg_ctl itself exits."""
        logger.info("embedded_pg: %s", " ".join(args))
        creation = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        if output_file is None:
            return subprocess.run(args, capture_output=True, text=True, timeout=timeout,
                                  stdin=subprocess.DEVNULL, creationflags=creation)
        with open(output_file, "a", encoding="utf-8") as out:
            proc = subprocess.run(args, stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                  timeout=timeout, creationflags=creation)
        tail = output_file.read_text(encoding="utf-8", errors="replace")[-2000:]
        return subprocess.CompletedProcess(args, proc.returncode, stdout=tail, stderr="")

    def ensure_initdb(self) -> bool:
        """Runs initdb when the data directory is empty or missing. Returns True when it did."""
        if (self.data_dir / "PG_VERSION").is_file():
            return False
        self.data_dir.parent.mkdir(parents=True, exist_ok=True)
        result = self._run([self._exe("initdb"), "-D", str(self.data_dir), "-U", SUPERUSER,
                            "-A", "trust", "-E", "UTF8", "--no-locale"], timeout=300)
        if result.returncode != 0:
            raise EmbeddedPostgresError(f"initdb failed: {result.stderr[-2000:]}")
        self.freshly_initialized = True
        return True

    def start(self) -> None:
        self.log_dir.mkdir(parents=True, exist_ok=True)
        if (self.data_dir / "postmaster.pid").is_file() and self.is_running():
            # Only a previous sidecar that died without stopping its child can own this data
            # directory; take it over rather than failing on the lock.
            logger.warning("embedded_pg: a server is already running on %s; stopping it first", self.data_dir)
            self.stop()
        log_file = self.log_dir / "postgres.log"
        options = f"-p {self.port} -c listen_addresses=127.0.0.1"
        result = self._run([self._exe("pg_ctl"), "start", "-w", "-t", str(STARTUP_TIMEOUT_SECS),
                            "-D", str(self.data_dir), "-l", str(log_file), "-o", options],
                           output_file=self.log_dir / "pg_ctl.log")
        if result.returncode != 0:
            raise EmbeddedPostgresError(f"pg_ctl start failed: {result.stdout[-1000:]}; see {log_file}")
        self._wait_ready()

    def stop(self) -> None:
        if not (self.data_dir / "postmaster.pid").is_file():
            return
        result = self._run([self._exe("pg_ctl"), "stop", "-w", "-m", "fast", "-D", str(self.data_dir)])
        if result.returncode != 0:
            logger.warning("embedded_pg: pg_ctl stop returned %s: %s", result.returncode, result.stderr[-500:])

    def is_running(self) -> bool:
        result = self._run([self._exe("pg_ctl"), "status", "-D", str(self.data_dir)], timeout=15)
        return result.returncode == 0

    def _wait_ready(self) -> None:
        deadline = time.monotonic() + STARTUP_TIMEOUT_SECS
        last = None
        while time.monotonic() < deadline:
            try:
                psycopg2.connect(self._maintenance_url(), connect_timeout=3).close()
                return
            except psycopg2.OperationalError as e:
                last = e
                time.sleep(0.5)
        raise EmbeddedPostgresError(f"postgres did not accept connections on port {self.port}: {last}")

    # ---- database provisioning ----

    def ensure_database(self) -> bool:
        """Creates the app database, applies schema.sql and provisions the read-only role
        the first time. Returns True when the database was created here."""
        conn = psycopg2.connect(self._maintenance_url())
        conn.autocommit = True
        try:
            cur = conn.cursor()
            cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (DB_NAME,))
            exists = cur.fetchone() is not None
            if not exists:
                cur.execute(f'CREATE DATABASE "{DB_NAME}"')
        finally:
            conn.close()
        self.apply_schema()
        self.provision_agent_role()
        return not exists

    def apply_schema(self) -> None:
        sql = self.schema_sql.read_text(encoding="utf-8")
        conn = psycopg2.connect(self.admin_url)
        try:
            with conn, conn.cursor() as cur:
                cur.execute(sql)
        finally:
            conn.close()

    def provision_agent_role(self) -> None:
        """Runs db/setup_agent_role.py in-process against this server; it reads the two URLs
        from the environment, so they are set for the duration of the call."""
        saved = {k: os.environ.get(k) for k in ("DATABASE_URL", "AGENT_DATABASE_URL")}
        os.environ["DATABASE_URL"] = self.admin_url
        os.environ["AGENT_DATABASE_URL"] = self.agent_url
        try:
            runpy.run_path(str(self.agent_role_script), run_name="__main__")
        except SystemExit as e:
            if e.code not in (None, 0):
                raise EmbeddedPostgresError(f"setup_agent_role failed: {e.code}")
        finally:
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def export_env(self) -> None:
        """Points the backend's connection helpers at this server."""
        os.environ["DATABASE_URL"] = self.admin_url
        os.environ["AGENT_DATABASE_URL"] = self.agent_url

    # ---- one call for the sidecar ----

    def bring_up(self) -> None:
        self.ensure_initdb()
        self.start()
        try:
            self.ensure_database()
        except Exception:
            self.stop()
            raise
        self.export_env()
