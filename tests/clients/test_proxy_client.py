"""Proxy client mode: with PROXY_URL set, the three vendor seams call the hosted proxy
instead of Anthropic / Voyage / r6data directly, and proxy rejections surface as
user-facing messages rather than raw HTTP failures."""
import json
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest

import siege_coach_backend.clients.anthropic_client as anthropic_client
import siege_coach_backend.clients.proxy_client as proxy_client
import siege_coach_backend.clients.r6data_client as r6data_client
import siege_coach_backend.data.schema_context as schema_context
import siege_coach_backend.dispatch as dispatch


@pytest.fixture(autouse=True)
def _clean_block():
    proxy_client.clear_block()
    yield
    proxy_client.clear_block()


@pytest.fixture
def proxy_env(monkeypatch):
    monkeypatch.setenv("PROXY_URL", "https://proxy.example/")
    monkeypatch.setenv("PROXY_INVITE_CODE", "abc-123")


def _resp(status, body=None, json_body=True):
    r = MagicMock()
    r.status_code = status
    r.headers = {"content-type": "application/json"} if json_body else {}
    r.json.return_value = body if body is not None else {}
    return r


def test_disabled_without_proxy_url(monkeypatch):
    monkeypatch.delenv("PROXY_URL", raising=False)
    assert proxy_client.enabled() is False


def test_ask_model_posts_kwargs_to_proxy_and_records_usage(proxy_env):
    anthropic_client.reset_usage()
    resp = _resp(200, {"text": "hi", "usage": {"input_tokens": 3, "output_tokens": 2}})
    with patch.object(proxy_client.requests, "post", return_value=resp) as mock_post:
        out = anthropic_client.ask_model("q", system="s", cache_system=True)

    assert out == "hi"
    args, kwargs = mock_post.call_args
    assert args[0] == "https://proxy.example/v1/ask-model"
    assert kwargs["headers"]["X-Invite-Code"] == "abc-123"
    assert "X-App-Version" in kwargs["headers"]
    assert kwargs["json"]["messages"] == [{"role": "user", "content": "q"}]
    assert kwargs["json"]["system"][0]["cache_control"] == {"type": "ephemeral"}
    usage = anthropic_client.get_usage()
    assert (usage["calls"], usage["input_tokens"], usage["output_tokens"]) == (1, 3, 2)


def test_embed_query_uses_proxy(proxy_env):
    resp = _resp(200, {"embeddings": [[0.5, 0.5]]})
    with patch.object(proxy_client.requests, "post", return_value=resp) as mock_post, \
         patch.object(schema_context, "_get_voyage", side_effect=AssertionError("must not call Voyage")):
        vec = schema_context._embed_query("who wins more?")

    assert vec == [0.5, 0.5]
    assert mock_post.call_args[0][0] == "https://proxy.example/v1/embed"
    assert mock_post.call_args[1]["json"] == {"texts": ["who wins more?"], "input_type": "query"}


def test_r6data_relay_carries_v2_path_and_reuses_status_handling(proxy_env):
    profile = {"stats": {"platform_families_full_profiles": []}, "account": {}}
    ok = _resp(200, {"status": 200, "body": json.dumps(profile)})
    with patch.object(proxy_client.requests, "get", return_value=ok) as mock_get:
        assert r6data_client.fetch_stats("GreasyJam", "uplay") == profile["stats"]
    assert mock_get.call_args[0][0] == "https://proxy.example/v1/r6data"
    params = mock_get.call_args[1]["params"]
    assert params["path"] == r6data_client.PROFILE_PATH
    assert params["nameOnPlatform"] == "GreasyJam"

    not_found = _resp(200, {"status": 404, "body": '{"code": "PLAYER_NOT_FOUND"}'})
    with patch.object(proxy_client.requests, "get", return_value=not_found):
        with pytest.raises(r6data_client.PlayerNotFoundError):
            r6data_client.fetch_stats("nobody", "uplay")


def test_401_maps_to_invite_error_and_is_remembered(proxy_env):
    with patch.object(proxy_client.requests, "post", return_value=_resp(401)):
        with pytest.raises(proxy_client.ProxyInviteError) as e:
            proxy_client.post("/v1/ask-model", {})
    assert "invite code" in str(e.value)
    assert proxy_client.blocked_reason() == str(e.value)


def test_429_carries_reset_time_and_block_expires(proxy_env):
    past = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
    body = {"error": {"message": "Daily limit reached.", "resets_at": past}}
    with patch.object(proxy_client.requests, "post", return_value=_resp(429, body)):
        with pytest.raises(proxy_client.ProxyQuotaError) as e:
            proxy_client.post("/v1/ask-model", {})
    assert str(e.value) == "Daily limit reached."
    assert e.value.resets_at is not None
    # The reset time has already passed, so the block clears on the next check.
    assert proxy_client.blocked_reason() is None


def test_426_maps_to_upgrade_error(proxy_env):
    with patch.object(proxy_client.requests, "post", return_value=_resp(426)):
        with pytest.raises(proxy_client.ProxyUpgradeError) as e:
            proxy_client.post("/v1/ask-model", {})
    assert "update" in str(e.value).lower()


def test_other_4xx_is_plain_proxy_error_and_not_remembered(proxy_env):
    with patch.object(proxy_client.requests, "post", return_value=_resp(503, {}, json_body=False)):
        with pytest.raises(proxy_client.ProxyError):
            proxy_client.post("/v1/ask-model", {})
    assert proxy_client.blocked_reason() is None


def test_answer_short_circuits_while_blocked(proxy_env):
    with patch.object(proxy_client.requests, "post", return_value=_resp(401)):
        with pytest.raises(proxy_client.ProxyInviteError):
            proxy_client.post("/v1/ask-model", {})

    with patch.object(dispatch, "classify_intent", side_effect=AssertionError("must not classify")):
        result = dispatch.answer("How many operators are there?")

    assert result["source"] == "proxy"
    assert result["rows"] == []
    assert "invite code" in result["error"]
