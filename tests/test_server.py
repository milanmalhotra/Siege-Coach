from unittest.mock import patch

from fastapi.testclient import TestClient

import server

client = TestClient(server.app)


def test_ask_endpoint_returns_answer_result():
    fake_result = {
        "sql": "SELECT 1;", "rows": [{"x": 1}], "error": None, "retries": 0, "source": "sql",
    }
    with patch.object(server.agent, "resolve_followup", return_value="What's the K/D of Ash?"), \
         patch.object(server.agent, "answer", return_value=fake_result):
        response = client.post("/api/ask", json={"question": "What's the K/D of Ash?", "history": []})

    assert response.status_code == 200
    assert response.json() == fake_result


def test_ask_endpoint_passes_history_to_resolve_followup():
    captured = {}

    def fake_resolve_followup(history, question):
        captured["history"] = history
        captured["question"] = question
        return "resolved question"

    with patch.object(server.agent, "resolve_followup", side_effect=fake_resolve_followup), \
         patch.object(server.agent, "answer",
                      return_value={"error": None, "rows": [], "sql": None, "retries": 0, "source": "sql"}):
        client.post("/api/ask", json={
            "question": "What about on defense?",
            "history": [{"question": "What's my K/D on Ash?", "answer": "1.2"}],
        })

    assert captured["question"] == "What about on defense?"
    assert captured["history"] == [{"question": "What's my K/D on Ash?", "answer": "1.2"}]


def test_ask_endpoint_defaults_history_to_empty_list_when_omitted():
    captured = {}

    def fake_resolve_followup(history, question):
        captured["history"] = history
        return question

    with patch.object(server.agent, "resolve_followup", side_effect=fake_resolve_followup), \
         patch.object(server.agent, "answer",
                      return_value={"error": None, "rows": [], "sql": None, "retries": 0, "source": "sql"}):
        response = client.post("/api/ask", json={"question": "What's my K/D on Ash?"})

    assert response.status_code == 200
    assert captured["history"] == []


def test_ask_endpoint_returns_clean_error_on_unexpected_exception():
    with patch.object(server.agent, "resolve_followup", return_value="question"), \
         patch.object(server.agent, "answer", side_effect=RuntimeError("boom")):
        response = client.post("/api/ask", json={"question": "question", "history": []})

    assert response.status_code == 200
    assert response.json()["error"] == "boom"


def test_ask_endpoint_rejects_malformed_request_body():
    response = client.post("/api/ask", json={"history": []})  # missing required "question"

    assert response.status_code == 422
