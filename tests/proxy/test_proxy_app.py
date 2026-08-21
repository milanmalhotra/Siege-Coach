"""The hosted proxy: invite-code auth, per-code daily caps, the version gate, and the three
passthrough shapes the backend's proxy_client expects. Vendor calls are mocked; the SQLite
store is a temp file per test."""
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

import siege_coach_proxy.app as proxy_app
from siege_coach_proxy.store import Store


@pytest.fixture
def store(tmp_path, monkeypatch):
    s = Store(str(tmp_path / "proxy.sqlite"))
    monkeypatch.setattr(proxy_app, "_store", s)
    return s


@pytest.fixture
def client(store):
    return TestClient(proxy_app.app)


def _headers(code, version="1.0.0"):
    return {"X-Invite-Code": code, "X-App-Version": version}


def _anthropic_response(text="ok", inp=10, out=5):
    usage = MagicMock(input_tokens=inp, output_tokens=out,
                      cache_creation_input_tokens=0, cache_read_input_tokens=0)
    return MagicMock(content=[MagicMock(text=text)], usage=usage)


def test_health_needs_no_code(client):
    assert client.get("/v1/health").json()["ok"] is True


def test_unknown_and_revoked_codes_are_401(client, store):
    r = client.post("/v1/ask-model", json={"model": "claude-sonnet-4-6", "messages": []},
                    headers=_headers("nope"))
    assert r.status_code == 401
    assert "invite code" in r.json()["error"]["message"]

    code = store.create_code("t")
    store.revoke_code(code)
    r = client.get("/v1/whoami", headers=_headers(code))
    assert r.status_code == 401


def test_whoami_reports_caps_and_usage(client, store):
    code = store.create_code("tester", daily_token_cap=1000, daily_r6data_cap=5)
    store.add_usage(code, tokens=40, llm_calls=1)
    body = client.get("/v1/whoami", headers=_headers(code)).json()
    assert body["label"] == "tester"
    assert body["daily_token_cap"] == 1000
    assert body["used_today"]["tokens"] == 40


def test_ask_model_forwards_and_records_tokens(client, store):
    code = store.create_code("t")
    fake = MagicMock()
    fake.messages.create.return_value = _anthropic_response("hello", 100, 20)
    payload = {"model": "claude-sonnet-4-6", "messages": [{"role": "user", "content": "q"}],
               "system": [{"type": "text", "text": "s", "cache_control": {"type": "ephemeral"}}],
               "max_tokens": 2048, "temperature": 0.0}
    with patch.object(proxy_app, "_get_anthropic", return_value=fake):
        r = client.post("/v1/ask-model", json=payload, headers=_headers(code))

    assert r.status_code == 200
    assert r.json()["text"] == "hello"
    assert r.json()["usage"]["input_tokens"] == 100
    kwargs = fake.messages.create.call_args.kwargs
    assert kwargs["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert store.usage_today(code) == {"tokens": 120, "llm_calls": 1, "r6data_calls": 0}


def test_ask_model_rejects_disallowed_model(client, store):
    code = store.create_code("t")
    r = client.post("/v1/ask-model", json={"model": "claude-opus-5", "messages": []},
                    headers=_headers(code))
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "model_not_allowed"


def test_daily_token_cap_returns_429_with_reset(client, store):
    code = store.create_code("t", daily_token_cap=50)
    store.add_usage(code, tokens=50)
    r = client.post("/v1/ask-model", json={"model": "claude-sonnet-4-6", "messages": []},
                    headers=_headers(code))
    assert r.status_code == 429
    err = r.json()["error"]
    assert err["code"] == "quota_exceeded"
    resets = datetime.fromisoformat(err["resets_at"])
    assert resets > datetime.now(timezone.utc)
    assert (resets.hour, resets.minute) == (0, 0)


def test_version_gate(client, store, monkeypatch):
    code = store.create_code("t")
    monkeypatch.setattr(proxy_app, "MIN_APP_VERSION", "1.2.0")
    assert client.get("/v1/whoami", headers=_headers(code, "1.1.9")).status_code == 426
    assert client.get("/v1/whoami", headers=_headers(code, "1.2.0")).status_code == 200
    assert client.get("/v1/whoami", headers=_headers(code, "0.0.0-dev")).status_code == 200


def test_embed_passthrough(client, store):
    code = store.create_code("t")
    fake = MagicMock()
    fake.embed.return_value = MagicMock(embeddings=[[0.1, 0.2]], total_tokens=7)
    with patch.object(proxy_app, "_get_voyage", return_value=fake):
        r = client.post("/v1/embed", json={"texts": ["q"], "input_type": "query"}, headers=_headers(code))
    assert r.json() == {"embeddings": [[0.1, 0.2]]}
    fake.embed.assert_called_once_with(["q"], model="voyage-3", input_type="query")


# --- the token cap has to count everything it claims to bound (issue #290) ---

def test_embed_counts_its_tokens_against_the_cap_it_checks(client, store):
    code = store.create_code("t")
    fake = MagicMock()
    fake.embed.return_value = MagicMock(embeddings=[[0.1, 0.2]], total_tokens=7)
    with patch.object(proxy_app, "_get_voyage", return_value=fake):
        client.post("/v1/embed", json={"texts": ["q"], "input_type": "query"}, headers=_headers(code))
    assert store.usage_today(code)["tokens"] == 7


def test_messages_counts_cached_tokens_not_just_the_uncached_pair(client, store):
    """On a cache hit almost all of the input arrives as cache_read; counting only input_tokens
    metered ~20 tokens for a ~2,900-token prompt."""
    code = store.create_code("t")
    usage = MagicMock(input_tokens=20, output_tokens=30,
                      cache_creation_input_tokens=0, cache_read_input_tokens=2864)
    fake = MagicMock()
    fake.messages.create.return_value = MagicMock(
        content=[MagicMock(text="hi")], usage=usage)
    with patch.object(proxy_app, "_get_anthropic", return_value=fake):
        client.post("/v1/ask-model",
                    json={"model": "claude-sonnet-4-6",
                          "messages": [{"role": "user", "content": "q"}], "max_tokens": 16},
                    headers=_headers(code))
    assert store.usage_today(code)["tokens"] == 20 + 30 + 2864


def test_r6data_relays_status_and_body_and_counts(client, store):
    code = store.create_code("t", daily_r6data_cap=2)
    resp = MagicMock(status_code=500, text="CollectorResultStatus::NotFound")
    with patch.object(proxy_app.requests, "get", return_value=resp) as mock_get:
        r = client.get("/v1/r6data", params={"path": "/r6/api/v2/profile", "nameOnPlatform": "x",
                                             "platformType": "uplay"}, headers=_headers(code))
    assert r.json() == {"status": 500, "body": "CollectorResultStatus::NotFound"}
    assert mock_get.call_args.args[0] == "https://public-api.arenyze.com/r6/api/v2/profile"
    assert mock_get.call_args.kwargs["params"] == {"nameOnPlatform": "x", "platformType": "uplay"}
    assert store.usage_today(code)["r6data_calls"] == 1


def test_r6data_rejects_unlisted_path_without_spending_shared_budget(client, store):
    code = store.create_code("t")
    with patch.object(store, "try_reserve_r6data") as reserve:
        r = client.get("/v1/r6data", params={"path": "/r6/api/v2/leaderboard"}, headers=_headers(code))
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "path_not_allowed"
    # A refused request must not consume the shared budget or the caller's own cap.
    reserve.assert_not_called()
    assert store.usage_today(code)["r6data_calls"] == 0


def test_r6data_per_code_cap_checked_before_shared_reserve(client, store):
    code = store.create_code("t", daily_r6data_cap=0)
    with patch.object(store, "try_reserve_r6data") as reserve:
        r = client.get("/v1/r6data", params={"path": "/r6/api/v2/profile"}, headers=_headers(code))
    assert r.status_code == 429
    reserve.assert_not_called()


def test_proxy_caps_match_live_budget_defaults(monkeypatch):
    """The proxy is the only gate on the shared r6data key; its shared-budget tiers must
    equal the backend's live_budget defaults or the gate silently over-admits."""
    monkeypatch.delenv("LIVE_API_MINUTE_CAP", raising=False)
    monkeypatch.delenv("LIVE_API_HOUR_CAP", raising=False)
    monkeypatch.delenv("LIVE_API_DAY_CAP", raising=False)
    import importlib
    import siege_coach_proxy.store as store_mod
    import siege_coach_backend.data.live_budget as live_budget
    store_caps = importlib.reload(store_mod).R6DATA_CAPS
    budget_caps = importlib.reload(live_budget).CAPS
    assert store_caps == budget_caps


def test_r6data_per_code_cap(client, store):
    code = store.create_code("t", daily_r6data_cap=1)
    store.add_usage(code, r6data_calls=1)
    r = client.get("/v1/r6data", params={"path": "/r6/api/v2/profile"}, headers=_headers(code))
    assert r.status_code == 429


def test_r6data_shared_budget(client, store):
    code = store.create_code("t")
    with patch.object(store, "try_reserve_r6data", return_value=False):
        r = client.get("/v1/r6data", params={"path": "/r6/api/v2/profile"}, headers=_headers(code))
    assert r.status_code == 429
    assert r.json()["error"]["code"] == "shared_r6data_budget"


def test_store_shared_budget_refuses_at_minute_cap(tmp_path, monkeypatch):
    import siege_coach_proxy.store as store_mod
    monkeypatch.setattr(store_mod, "R6DATA_CAPS", {"minute": 2, "hour": 100, "day": 100})
    monkeypatch.setattr(store_mod, "R6DATA_SAFETY_FRACTION", 1.0)
    s = Store(str(tmp_path / "p.sqlite"))
    now = datetime(2026, 8, 17, 12, 0, tzinfo=timezone.utc)
    assert s.try_reserve_r6data(now) and s.try_reserve_r6data(now)
    assert s.try_reserve_r6data(now) is False
    # Next minute is a fresh bucket.
    assert s.try_reserve_r6data(datetime(2026, 8, 17, 12, 1, tzinfo=timezone.utc))


def test_admin_cli_roundtrip(tmp_path, capsys):
    from siege_coach_proxy import admin
    db = str(tmp_path / "a.sqlite")
    admin.main(["--db", db, "new-code", "friend", "--tokens", "123"])
    code = capsys.readouterr().out.strip()
    assert len(code) == 14
    admin.main(["--db", db, "list"])
    assert "friend" in capsys.readouterr().out
    admin.main(["--db", db, "revoke", code])
    assert capsys.readouterr().out.strip() == "revoked"
    assert Store(db).get_code(code)["revoked"] == 1
