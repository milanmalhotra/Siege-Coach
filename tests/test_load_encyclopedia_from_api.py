from unittest.mock import MagicMock, patch

import load_encyclopedia_from_api as enc_loader


def test_r6_get_returns_json_on_success(monkeypatch):
    monkeypatch.setenv("R6DATA_API_KEY", "test-key")
    fake_response = MagicMock()
    fake_response.status_code = 200
    fake_response.json.return_value = [{"name": "Ash"}]

    with patch("load_encyclopedia_from_api.requests.get", return_value=fake_response) as mock_get:
        result = enc_loader._r6_get("operators")

    assert result == [{"name": "Ash"}]
    assert mock_get.call_args.kwargs["headers"] == {"api-key": "test-key"}
    assert mock_get.call_args.kwargs["params"] == {}


def test_r6_get_raises_on_error_status(monkeypatch):
    monkeypatch.setenv("R6DATA_API_KEY", "test-key")
    fake_response = MagicMock()
    fake_response.status_code = 500
    fake_response.text = "internal error"

    with patch("load_encyclopedia_from_api.requests.get", return_value=fake_response):
        try:
            enc_loader._r6_get("operators")
            assert False, "expected R6DataCatalogError"
        except enc_loader.R6DataCatalogError as e:
            assert e.status_code == 500
            assert "internal error" in e.body


def test_r6_get_raises_without_api_key(monkeypatch):
    monkeypatch.delenv("R6DATA_API_KEY", raising=False)
    try:
        enc_loader._r6_get("operators")
        assert False, "expected RuntimeError"
    except RuntimeError as e:
        assert "R6DATA_API_KEY" in str(e)
