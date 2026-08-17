"""r6data v2 transport: one /profile call carries five of the old per-type bodies as
sub-objects, /operators carries the sixth. Each fetch function must hit the right path with
the right params and return only its sub-object, so downstream parsers see v1-identical
shapes."""
import json
from unittest.mock import MagicMock, patch

import pytest

import siege_coach_backend.clients.r6data_client as r6data_client


def _resp(status, body):
    r = MagicMock()
    r.status_code = status
    r.json.return_value = body
    r.text = json.dumps(body)
    return r


PROFILE = {
    "player": {"nameOnPlatform": "Xquiset", "platformType": "uplay"},
    "stats": {"platform_families_full_profiles": []},
    "account": {"level": 1, "xp": 0, "profiles": []},
    "banned": {"isBanned": False, "banAlerts": []},
    "seasons": {"data": {"segments": []}},
    "history": {"data": {"history": {"data": []}}},
}


@pytest.mark.parametrize("fn, key", [
    (r6data_client.fetch_stats, "stats"),
    (r6data_client.fetch_account_info, "account"),
    (r6data_client.fetch_is_banned, "banned"),
    (r6data_client.fetch_seasons_stats, "seasons"),
    (r6data_client.fetch_rank_points_history, "history"),
])
def test_profile_backed_fetches_return_their_sub_object(monkeypatch, fn, key):
    monkeypatch.setenv("R6DATA_API_KEY", "test-key")
    with patch.object(r6data_client.requests, "get", return_value=_resp(200, PROFILE)) as mock_get:
        result = fn("Xquiset", "uplay")

    args, kwargs = mock_get.call_args
    assert args[0] == "https://public-api.arenyze.com/r6/api/v2/profile"
    assert kwargs["params"]["nameOnPlatform"] == "Xquiset"
    assert kwargs["params"]["platformType"] == "uplay"
    assert kwargs["headers"] == {"api-key": "test-key"}
    assert result == PROFILE[key]


def test_fetch_operator_stats_uses_operators_path(monkeypatch):
    monkeypatch.setenv("R6DATA_API_KEY", "test-key")
    body = {"player": {}, "filters": {}, "operators": {"operators": [{"operator": "Ash"}], "seasonYear": "Y10"}}
    with patch.object(r6data_client.requests, "get", return_value=_resp(200, body)) as mock_get:
        result = r6data_client.fetch_operator_stats("Xquiset", "uplay")

    assert mock_get.call_args[0][0] == "https://public-api.arenyze.com/r6/api/v2/operators"
    assert result == body["operators"]


def test_404_is_player_not_found(monkeypatch):
    monkeypatch.setenv("R6DATA_API_KEY", "test-key")
    r = _resp(404, {"error": "Player not found", "code": "PLAYER_NOT_FOUND"})
    with patch.object(r6data_client.requests, "get", return_value=r):
        with pytest.raises(r6data_client.PlayerNotFoundError) as e:
            r6data_client.fetch_stats("nobody", "uplay")
    assert e.value.username == "nobody"


def test_401_is_auth_error(monkeypatch):
    monkeypatch.setenv("R6DATA_API_KEY", "bad")
    with patch.object(r6data_client.requests, "get", return_value=_resp(401, {"error": "Invalid API Key"})):
        with pytest.raises(r6data_client.R6DataAuthError):
            r6data_client.fetch_stats("Xquiset", "uplay")


def test_missing_sub_object_is_api_error(monkeypatch):
    monkeypatch.setenv("R6DATA_API_KEY", "test-key")
    with patch.object(r6data_client.requests, "get", return_value=_resp(200, {"player": {}})):
        with pytest.raises(r6data_client.R6DataAPIError):
            r6data_client.fetch_stats("Xquiset", "uplay")


def test_v1_style_not_found_body_still_detected(monkeypatch):
    monkeypatch.setenv("R6DATA_API_KEY", "test-key")
    r = _resp(500, {})
    r.text = '{"error": "... CollectorResultStatus::NotFound ..."}'
    with patch.object(r6data_client.requests, "get", return_value=r):
        with pytest.raises(r6data_client.PlayerNotFoundError):
            r6data_client.fetch_stats("nobody", "uplay")


def test_503_throttle_retries_once_after_retry_after(monkeypatch):
    monkeypatch.setenv("R6DATA_API_KEY", "test-key")
    throttled = _resp(503, {"code": "STATS_UPSTREAM_THROTTLED", "retryAfter": 18})
    with patch.object(r6data_client.requests, "get", side_effect=[throttled, _resp(200, PROFILE)]) as mock_get, \
         patch.object(r6data_client.time, "sleep") as mock_sleep:
        result = r6data_client.fetch_stats("Xquiset", "uplay")

    assert result == PROFILE["stats"]
    assert mock_get.call_count == 2
    mock_sleep.assert_called_once_with(min(18, r6data_client.THROTTLE_RETRY_MAX_WAIT_SECS))


def test_503_throttle_gives_up_after_one_retry(monkeypatch):
    monkeypatch.setenv("R6DATA_API_KEY", "test-key")
    throttled = _resp(503, {"code": "STATS_UPSTREAM_THROTTLED", "retryAfter": 1})
    with patch.object(r6data_client.requests, "get", side_effect=[throttled, throttled]) as mock_get, \
         patch.object(r6data_client.time, "sleep"):
        with pytest.raises(r6data_client.R6DataAPIError) as e:
            r6data_client.fetch_stats("Xquiset", "uplay")
    assert e.value.status_code == 503
    assert mock_get.call_count == 2


def test_other_503_is_not_retried(monkeypatch):
    monkeypatch.setenv("R6DATA_API_KEY", "test-key")
    with patch.object(r6data_client.requests, "get", return_value=_resp(503, {"error": "down"})) as mock_get:
        with pytest.raises(r6data_client.R6DataAPIError):
            r6data_client.fetch_stats("Xquiset", "uplay")
    assert mock_get.call_count == 1
