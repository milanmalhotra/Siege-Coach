"""Desktop settings file and the invite-code endpoints around it."""
import json
from unittest.mock import patch

from fastapi.testclient import TestClient

import siege_coach_backend.app_config as app_config
import siege_coach_backend.clients.proxy_client as proxy_client
import siege_coach_backend.server as server


def test_load_save_roundtrip_and_missing(tmp_path, monkeypatch):
    monkeypatch.setenv("SIEGE_COACH_DATA_DIR", str(tmp_path))
    assert app_config.load() == {}
    assert app_config.get_invite_code() is None
    monkeypatch.delenv("PROXY_INVITE_CODE", raising=False)
    app_config.set_invite_code("  abcd-1234-ef56 ")
    assert json.loads((tmp_path / "config.json").read_text())["invite_code"] == "abcd-1234-ef56"
    assert app_config.get_invite_code() == "abcd-1234-ef56"
    import os
    assert os.environ["PROXY_INVITE_CODE"] == "abcd-1234-ef56"


def test_unreadable_config_is_empty(tmp_path, monkeypatch):
    monkeypatch.setenv("SIEGE_COACH_DATA_DIR", str(tmp_path))
    (tmp_path / "config.json").write_text("{not json")
    assert app_config.load() == {}


def test_apply_to_env_does_not_override_developer_env(tmp_path, monkeypatch):
    monkeypatch.setenv("SIEGE_COACH_DATA_DIR", str(tmp_path))
    app_config.save({"invite_code": "stored"})
    monkeypatch.setenv("PROXY_INVITE_CODE", "from-env")
    app_config.apply_to_env()
    import os
    assert os.environ["PROXY_INVITE_CODE"] == "from-env"
    monkeypatch.delenv("PROXY_INVITE_CODE")
    app_config.apply_to_env()
    assert os.environ["PROXY_INVITE_CODE"] == "stored"


def test_app_config_endpoint(monkeypatch):
    client = TestClient(server.app)
    monkeypatch.delenv("PROXY_URL", raising=False)
    monkeypatch.delenv("PROXY_INVITE_CODE", raising=False)
    assert client.get("/api/app-config").json()["proxy"] is False
    monkeypatch.setenv("PROXY_URL", "https://proxy.example")
    monkeypatch.setenv("PROXY_INVITE_CODE", "x")
    body = client.get("/api/app-config").json()
    assert body["proxy"] is True and body["invite_code_set"] is True and "app_version" in body


def test_invite_code_endpoint_verifies_then_stores(tmp_path, monkeypatch):
    client = TestClient(server.app)
    monkeypatch.setenv("SIEGE_COACH_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("PROXY_URL", "https://proxy.example")
    monkeypatch.delenv("PROXY_INVITE_CODE", raising=False)

    assert client.post("/api/invite-code", json={"code": "  "}).json()["ok"] is False

    with patch.object(proxy_client, "whoami", side_effect=proxy_client.ProxyInviteError("Your invite code was not recognized.")):
        body = client.post("/api/invite-code", json={"code": "bad"}).json()
    assert body == {"ok": False, "error": "Your invite code was not recognized."}
    assert not (tmp_path / "config.json").exists()

    with patch.object(proxy_client, "whoami", return_value={"label": "friend"}) as whoami:
        body = client.post("/api/invite-code", json={"code": "good-code"}).json()
    whoami.assert_called_once_with("good-code")
    assert body == {"ok": True, "label": "friend", "error": None}
    assert app_config.get_invite_code() == "good-code"


def test_invite_code_endpoint_without_proxy(monkeypatch):
    client = TestClient(server.app)
    monkeypatch.delenv("PROXY_URL", raising=False)
    assert client.post("/api/invite-code", json={"code": "abc"}).json()["ok"] is False
