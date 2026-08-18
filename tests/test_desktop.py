"""Desktop sidecar plumbing: the backend can serve the built frontend from one origin, and
the sidecar entry point publishes a free loopback port for the Tauri shell."""
import socket
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

import siege_coach_backend.desktop as desktop
import siege_coach_backend.server as server


def _dist(tmp_path: Path) -> Path:
    d = tmp_path / "dist"
    d.mkdir()
    (d / "index.html").write_text("<html><body>siege</body></html>", encoding="utf-8")
    (d / "app.js").write_text("console.log(1)", encoding="utf-8")
    return d


def test_static_dir_prefers_env_and_requires_index(tmp_path, monkeypatch):
    monkeypatch.setenv("SIEGE_COACH_STATIC_DIR", str(tmp_path / "missing"))
    assert server.static_dir() is None
    d = _dist(tmp_path)
    monkeypatch.setenv("SIEGE_COACH_STATIC_DIR", str(d))
    assert server.static_dir() == d


def test_mount_static_serves_index_and_assets_without_shadowing_api(tmp_path):
    application = FastAPI()

    @application.get("/api/ping")
    def ping():
        return {"ok": True}

    assert server.mount_static(application, _dist(tmp_path)) is True
    client = TestClient(application)
    assert client.get("/").text.startswith("<html>")
    assert client.get("/app.js").text == "console.log(1)"
    assert client.get("/api/ping").json() == {"ok": True}


def test_mount_static_is_a_noop_without_a_build():
    application = FastAPI()
    assert server.mount_static(application, None) is False
    assert TestClient(application).get("/").status_code == 404


def test_pick_free_port_is_bindable():
    port = desktop.pick_free_port()
    assert 1024 < port < 65536
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", port))


def test_write_port_file_and_data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("SIEGE_COACH_DATA_DIR", str(tmp_path / "SiegeCoach"))
    assert desktop.data_dir() == tmp_path / "SiegeCoach"
    path = desktop.write_port_file(43210, desktop.data_dir())
    assert path == tmp_path / "SiegeCoach" / "port"
    assert path.read_text(encoding="utf-8") == "43210"
    assert not (tmp_path / "SiegeCoach" / "port.tmp").exists()


def test_data_dir_defaults_to_localappdata(monkeypatch):
    monkeypatch.delenv("SIEGE_COACH_DATA_DIR", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", r"C:\Users\x\AppData\Local")
    assert desktop.data_dir() == Path(r"C:\Users\x\AppData\Local") / "SiegeCoach"
