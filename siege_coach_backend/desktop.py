"""
Desktop entry point: the Tauri shell runs this as its sidecar. Binds the API and the built
frontend to a free loopback port, publishes the port where the shell reads it, and serves
until the process is terminated.

    python -m siege_coach_backend.desktop

Env: SIEGE_COACH_DATA_DIR (default %LOCALAPPDATA%\SiegeCoach) holds the port file and,
later, the embedded Postgres data directory; SIEGE_COACH_STATIC_DIR points at the frontend
build (server.static_dir() falls back to siege_coach_frontend/dist).
"""

import logging
import os
import socket
from pathlib import Path

import uvicorn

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


def main() -> None:
    from siege_coach_backend.server import app, static_dir  # noqa: WPS433 (import after env is set)

    if static_dir() is None:
        logger.warning("desktop: no frontend build found; only the API will be served")
    port = pick_free_port()
    port_file = write_port_file(port, data_dir())
    logger.info("desktop: serving on http://127.0.0.1:%d (port file %s)", port, port_file)
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="info")


if __name__ == "__main__":
    main()
