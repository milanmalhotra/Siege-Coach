"""
Desktop entry point: the Tauri shell runs this as its sidecar. Brings up the embedded
Postgres (when bundled binaries are present), binds the API and the built frontend to a free
loopback port, publishes the port where the shell reads it, and serves until terminated.

    python -m siege_coach_backend.desktop

Env: SIEGE_COACH_DATA_DIR (default %LOCALAPPDATA%/SiegeCoach) holds the port file, pgdata
and logs; SIEGE_COACH_PG_BIN points at the Postgres binaries (embedded_pg.default_bin_dir()
falls back to the checkout's fetched copy, and to no embedded server at all, in which case
DATABASE_URL is used as in dev); SIEGE_COACH_STATIC_DIR points at the frontend build.
"""

import logging
import os
import socket
from pathlib import Path
from typing import Optional

import uvicorn

from siege_coach_backend import embedded_pg, seed_restore, winjob
import siege_coach_backend.config.logging_config as logging_config

logger = logging.getLogger(__name__)


def data_dir() -> Path:
    configured = os.getenv("SIEGE_COACH_DATA_DIR")
    if configured:
        return Path(configured)
    base = os.getenv("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "SiegeCoach"


def pick_free_port() -> int:
    """Asks the OS for a free loopback port. The tiny window between closing this socket
    and uvicorn binding it is the accepted, conventional race."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def write_port_file(port: int, directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "port"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(str(port), encoding="utf-8")
    os.replace(tmp, path)
    return path


def start_embedded_postgres(base: Path) -> Optional[embedded_pg.EmbeddedPostgres]:
    """Brings up the bundled Postgres under base/pgdata and points DATABASE_URL at it.
    Returns None when no binaries are available (dev: keep using the system Postgres)."""
    bin_dir = embedded_pg.default_bin_dir()
    if bin_dir is None:
        logger.info("desktop: no embedded Postgres binaries; using DATABASE_URL as configured")
        return None
    pg = embedded_pg.EmbeddedPostgres(bin_dir, base / "pgdata", pick_free_port(), log_dir=base / "logs")
    pg.bring_up()
    logger.info("desktop: embedded Postgres on port %d (fresh=%s)", pg.port, pg.freshly_initialized)
    seed = seed_restore.default_seed_path()
    if seed is not None and seed_restore.database_is_empty(pg.admin_url):
        # Runs while the API is already up; the welcome screen polls /api/bootstrap-status.
        logger.info("desktop: empty database, restoring seed %s in the background", seed)
        seed_restore.start_in_background(seed, pg.admin_url)
    elif seed is None:
        logger.warning("desktop: no seed file found; the database starts empty")
    return pg


def main() -> None:
    logging_config.configure_logging()
    winjob.assign_self_to_kill_on_close_job()
    base = data_dir()
    pg = start_embedded_postgres(base)
    try:
        # Imported after the DB env is set: server.py's import chain reads DATABASE_URL lazily,
        # but the static mount and logging config run at import time.
        from siege_coach_backend.server import app, static_dir

        if static_dir() is None:
            logger.warning("desktop: no frontend build found; only the API will be served")
        port = pick_free_port()
        port_file = write_port_file(port, base)
        logger.info("desktop: serving on http://127.0.0.1:%d (port file %s)", port, port_file)
        uvicorn.run(app, host="127.0.0.1", port=port, log_level="info")
    finally:
        if pg is not None:
            pg.stop()


if __name__ == "__main__":
    main()
