"""Never-raise contract (ADR-0005) across the proxy seam: every ProxyError subclass must fold
into get_live_stats's {error/warning} shape, an r6data-scoped quota block must not refuse
unrelated question types, and whoami must never poison the remembered block."""
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest

import siege_coach_backend.clients.proxy_client as proxy_client
import siege_coach_backend.data.live_stats as live_stats
import siege_coach_backend.dispatch as dispatch


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    proxy_client.clear_block()
    monkeypatch.setenv("PROXY_URL", "https://proxy.example")
    monkeypatch.setenv("PROXY_INVITE_CODE", "abc")
    yield
    proxy_client.clear_block()


def _proxy_resp(status, body=None):
    r = MagicMock()
    r.status_code = status
    r.headers = {"content-type": "application/json"}
    r.json.return_value = body if body is not None else {}
    return r


def _quota_body(hours=1):
    resets = (datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat()
    return {"error": {"message": "Daily limit reached.", "resets_at": resets}}


@pytest.mark.parametrize("status, body", [(429, _quota_body()), (401, None), (426, None)])
def test_get_live_stats_folds_every_proxy_rejection(status, body, monkeypatch):
    monkeypatch.setattr(live_stats, "_get_cached", lambda *a, **k: None)
    monkeypatch.setattr(live_stats.live_budget, "try_reserve_call", lambda **k: True)
    released = []
    monkeypatch.setattr(live_stats.live_budget, "release_call", lambda **k: released.append(1))

    with patch.object(proxy_client.requests, "get", return_value=_proxy_resp(status, body)):
        result = live_stats.get_live_stats("GreasyJam", "uplay", "stats")

    assert result["rows"] == []
    assert isinstance(result["error"], str) and result["error"]
    assert released, "a proxy rejection never reached r6data; the local reservation must be released"


def test_get_live_stats_serves_stale_cache_on_proxy_quota(monkeypatch):
    cached = {"raw_json": {"platform_families_full_profiles": []},
              "fetched_at": datetime(2026, 8, 1, tzinfo=timezone.utc)}
    monkeypatch.setattr(live_stats, "_get_cached", lambda *a, **k: cached)
    monkeypatch.setattr(live_stats, "_is_stale", lambda *_: True)
    monkeypatch.setattr(live_stats.live_budget, "try_reserve_call", lambda **k: True)
    monkeypatch.setattr(live_stats.live_budget, "release_call", lambda **k: None)
    monkeypatch.setattr(live_stats, "_normalize_and_enrich", lambda *a: [{"row": 1}])

    with patch.object(proxy_client.requests, "get", return_value=_proxy_resp(429, _quota_body())):
        result = live_stats.get_live_stats("GreasyJam", "uplay", "stats")

    assert result["error"] is None
    assert result["stale"] is True and result["rows"] == [{"row": 1}]
    assert "Daily limit reached." in result["warning"]


def test_r6data_quota_block_does_not_refuse_other_questions():
    # Trip the r6data scope the way the live path would.
    with patch.object(proxy_client.requests, "get", return_value=_proxy_resp(429, _quota_body())):
        with pytest.raises(proxy_client.ProxyQuotaError):
            proxy_client.get("/v1/r6data", {})
    assert proxy_client.blocked_reason(proxy_client.SCOPE_R6DATA) is not None
    assert proxy_client.blocked_reason(proxy_client.SCOPE_LLM) is None

    # answer() must still classify and answer a historical question.
    with patch.object(dispatch, "classify_intent") as classify:
        classify.return_value = {"intent": "out_of_scope"}
        result = dispatch.answer("How many operators are there?")
    classify.assert_called_once()
    assert result["source"] == "out_of_scope"


def test_llm_quota_and_invite_errors_still_block_everything():
    with patch.object(proxy_client.requests, "post", return_value=_proxy_resp(429, _quota_body())):
        with pytest.raises(proxy_client.ProxyQuotaError):
            proxy_client.post("/v1/ask-model", {})
    assert proxy_client.blocked_reason(proxy_client.SCOPE_LLM) is not None

    proxy_client.clear_block()
    with patch.object(proxy_client.requests, "get", return_value=_proxy_resp(401)):
        with pytest.raises(proxy_client.ProxyInviteError):
            proxy_client.get("/v1/r6data", {})
    # An invalid code affects every scope, whichever seam saw it first.
    assert proxy_client.blocked_reason(proxy_client.SCOPE_LLM) is not None
    assert proxy_client.blocked_reason(proxy_client.SCOPE_R6DATA) is not None


def test_whoami_rejection_is_never_remembered():
    with patch.object(proxy_client.requests, "get", return_value=_proxy_resp(401)):
        with pytest.raises(proxy_client.ProxyInviteError):
            proxy_client.whoami("typo-code")
    assert proxy_client.blocked_reason(proxy_client.SCOPE_LLM) is None
    assert proxy_client.blocked_reason(proxy_client.SCOPE_R6DATA) is None


def test_whoami_success_clears_an_existing_block():
    with patch.object(proxy_client.requests, "post", return_value=_proxy_resp(401)):
        with pytest.raises(proxy_client.ProxyInviteError):
            proxy_client.post("/v1/ask-model", {})
    assert proxy_client.blocked_reason() is not None
    with patch.object(proxy_client.requests, "get", return_value=_proxy_resp(200, {"label": "x"})):
        proxy_client.whoami("good-code")
    assert proxy_client.blocked_reason() is None
