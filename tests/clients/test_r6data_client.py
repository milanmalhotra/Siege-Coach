from unittest.mock import MagicMock, patch

import siege_coach_backend.clients.r6data_client as r6data_client


def test_fetch_rank_points_history_calls_seasonalStats_endpoint(monkeypatch):
    monkeypatch.setenv("R6DATA_API_KEY", "test-key")
    fake_response = MagicMock()
    fake_response.status_code = 200
    fake_response.json.return_value = {"data": {"history": {"data": []}}}

    with patch("siege_coach_backend.clients.r6data_client.requests.get",
               return_value=fake_response) as mock_get:
        result = r6data_client.fetch_rank_points_history("Xquiset", "uplay")

    _, kwargs = mock_get.call_args
    assert kwargs["params"] == {
        "type": "seasonalStats",
        "nameOnPlatform": "Xquiset",
        "platformType": "uplay",
    }
    assert kwargs["headers"] == {"api-key": "test-key"}
    assert result == {"data": {"history": {"data": []}}}
