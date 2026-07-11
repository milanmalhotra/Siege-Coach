import siege_coach_backend.agent as agent


def test_default_username_backfills_empty_live_classification(monkeypatch):
    monkeypatch.setattr(agent, "classify_intent", lambda q: {
        "intent": "live_player", "usernames": [], "platform": None,
        "stat_type": "stats"})
    captured = {}

    def fake_answer_live(question, classification):
        captured.update(classification)
        return {"sql": None, "rows": [], "error": "x", "retries": 0, "source": "live"}
    monkeypatch.setattr(agent, "answer_live", fake_answer_live)

    agent.answer("how am I doing?", narrate=False, default_username="greasyjam")
    assert captured["usernames"] == ["greasyjam"]


def test_default_username_never_overrides_an_explicit_name(monkeypatch):
    monkeypatch.setattr(agent, "classify_intent", lambda q: {
        "intent": "live_player", "usernames": ["someoneelse"], "platform": None,
        "stat_type": "stats"})
    captured = {}

    def fake_answer_live(question, classification):
        captured.update(classification)
        return {"sql": None, "rows": [], "error": "x", "retries": 0, "source": "live"}
    monkeypatch.setattr(agent, "answer_live", fake_answer_live)

    agent.answer("how is someoneelse doing?", narrate=False,
                 default_username="greasyjam")
    assert captured["usernames"] == ["someoneelse"]


def test_default_username_does_not_touch_historical_intent(monkeypatch):
    monkeypatch.setattr(agent, "classify_intent", lambda q: {
        "intent": "historical", "usernames": [], "platform": None, "stat_type": None})
    monkeypatch.setattr(agent, "get_schema_context", lambda q: "schema")
    monkeypatch.setattr(agent, "ask_model", lambda *a, **k: "SELECT 1")
    monkeypatch.setattr(agent, "run_query", lambda sql: [{"one": 1}])

    result = agent.answer("which map has the most rounds?", narrate=False,
                          default_username="greasyjam")
    assert result["source"] == "sql"
