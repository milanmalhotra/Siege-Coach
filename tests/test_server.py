import threading
import time
from unittest.mock import patch

from fastapi.testclient import TestClient

import siege_coach_backend.server as server

client = TestClient(server.app)


def test_ask_endpoint_returns_answer_result():
    fake_result = {
        "sql": "SELECT 1;", "rows": [{"x": 1}], "error": None, "retries": 0, "source": "sql",
    }
    with patch.object(server, "resolve_followup", return_value="What's the K/D of Ash?"), \
         patch.object(server, "answer", return_value=fake_result):
        response = client.post("/api/ask", json={"question": "What's the K/D of Ash?", "history": []})

    assert response.status_code == 200
    assert response.json() == fake_result


def test_ask_endpoint_passes_history_to_resolve_followup():
    captured = {}

    def fake_resolve_followup(history, question):
        captured["history"] = history
        captured["question"] = question
        return "resolved question"

    with patch.object(server, "resolve_followup", side_effect=fake_resolve_followup), \
         patch.object(server, "answer",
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

    with patch.object(server, "resolve_followup", side_effect=fake_resolve_followup), \
         patch.object(server, "answer",
                      return_value={"error": None, "rows": [], "sql": None, "retries": 0, "source": "sql"}):
        response = client.post("/api/ask", json={"question": "What's my K/D on Ash?"})

    assert response.status_code == 200
    assert captured["history"] == []


def test_ask_endpoint_returns_clean_error_on_unexpected_exception():
    with patch.object(server, "resolve_followup", return_value="question"), \
         patch.object(server, "answer", side_effect=RuntimeError("boom")):
        response = client.post("/api/ask", json={"question": "question", "history": []})

    assert response.status_code == 200
    assert response.json()["error"] == "boom"


def test_ask_endpoint_rejects_malformed_request_body():
    response = client.post("/api/ask", json={"history": []})  # missing required "question"

    assert response.status_code == 422


def test_setup_rejects_bad_folder_and_bad_gamertag(monkeypatch, tmp_path):
    monkeypatch.setattr(server.live_stats, "get_live_stats",
                        lambda u, p, s: {"rows": [], "error": "player not found"})
    resp = client.post("/api/setup", json={
        "gamertag": "nosuchplayer", "replay_dir": str(tmp_path / "missing")})
    body = resp.json()
    assert body["ok"] is False
    assert body["errors"]["gamertag"] == "Gamertag not found on Ubisoft servers"
    assert body["errors"]["replay_dir"] == "Folder not found or contains no .rec files"


def test_setup_accepts_valid_inputs(monkeypatch, tmp_path):
    server._reset_ingest_state_for_tests()
    (tmp_path / "Match-2026-01-01").mkdir()
    monkeypatch.setattr(server.live_stats, "get_live_stats",
                        lambda u, p, s: {"rows": [{"kd": 1.0}], "error": None})
    # A successful setup starts a real ingestion thread; without this mock it would
    # hit the real database AND race later tests by writing state="done" mid-run.
    monkeypatch.setattr(server.replay_ingest, "sync_replays_with_progress",
                        lambda replay_dir, cb: None)
    resp = client.post("/api/setup", json={
        "gamertag": "greasyjam", "replay_dir": str(tmp_path)})
    body = resp.json()
    assert body == {"ok": True, "errors": {"gamertag": None, "replay_dir": None}}


def test_setup_folder_with_no_match_subfolders_is_invalid(monkeypatch, tmp_path):
    monkeypatch.setattr(server.live_stats, "get_live_stats",
                        lambda u, p, s: {"rows": [{"kd": 1.0}], "error": None})
    resp = client.post("/api/setup", json={
        "gamertag": "greasyjam", "replay_dir": str(tmp_path)})
    assert resp.json()["errors"]["replay_dir"] == "Folder not found or contains no .rec files"


def test_setup_never_raises(monkeypatch):
    def boom(u, p, s):
        raise RuntimeError("api down")
    monkeypatch.setattr(server.live_stats, "get_live_stats", boom)
    resp = client.post("/api/setup", json={"gamertag": "x", "replay_dir": ""})
    assert resp.status_code == 200
    assert resp.json()["ok"] is False


def test_ingest_status_starts_idle():
    server._reset_ingest_state_for_tests()
    assert client.get("/api/ingest-status").json() == {
        "state": "idle", "matches_done": 0, "matches_total": 0, "rounds_ingested": 0,
        "phase": "ingesting"}


def test_setup_success_runs_ingestion_and_reaches_done(monkeypatch, tmp_path):
    server._reset_ingest_state_for_tests()
    (tmp_path / "Match-2026-01-01").mkdir()
    monkeypatch.setattr(server.live_stats, "get_live_stats",
                        lambda u, p, s: {"rows": [{"kd": 1.0}], "error": None})

    def fake_sync(replay_dir, cb):
        cb({"matches_done": 0, "matches_total": 2, "rounds_ingested": 0})
        cb({"matches_done": 2, "matches_total": 2, "rounds_ingested": 9})
    monkeypatch.setattr(server.replay_ingest, "sync_replays_with_progress", fake_sync)

    assert client.post("/api/setup", json={
        "gamertag": "greasyjam", "replay_dir": str(tmp_path)}).json()["ok"] is True

    deadline = time.time() + 5
    while time.time() < deadline:
        body = client.get("/api/ingest-status").json()
        if body["state"] == "done":
            break
        time.sleep(0.05)
    assert body == {"state": "done", "matches_done": 2,
                    "matches_total": 2, "rounds_ingested": 9, "phase": "ingesting"}


def test_setup_success_ingestion_failure_reaches_error_state(monkeypatch, tmp_path):
    server._reset_ingest_state_for_tests()
    (tmp_path / "Match-2026-01-01").mkdir()
    monkeypatch.setattr(server.live_stats, "get_live_stats",
                        lambda u, p, s: {"rows": [{"kd": 1.0}], "error": None})

    def fake_sync(replay_dir, cb):
        raise RuntimeError("ingestion blew up")
    monkeypatch.setattr(server.replay_ingest, "sync_replays_with_progress", fake_sync)

    assert client.post("/api/setup", json={
        "gamertag": "greasyjam", "replay_dir": str(tmp_path)}).json()["ok"] is True

    deadline = time.time() + 5
    while time.time() < deadline:
        body = client.get("/api/ingest-status").json()
        if body["state"] == "error":
            break
        time.sleep(0.05)
    assert body["state"] == "error"


def test_second_setup_while_running_does_not_start_second_thread(monkeypatch, tmp_path):
    server._reset_ingest_state_for_tests()
    (tmp_path / "Match-2026-01-01").mkdir()
    monkeypatch.setattr(server.live_stats, "get_live_stats",
                        lambda u, p, s: {"rows": [{"kd": 1.0}], "error": None})
    started = []
    release = threading.Event()

    def slow_sync(replay_dir, cb):
        started.append(1)
        release.wait(timeout=5)
    monkeypatch.setattr(server.replay_ingest, "sync_replays_with_progress", slow_sync)

    client.post("/api/setup", json={"gamertag": "g", "replay_dir": str(tmp_path)})
    client.post("/api/setup", json={"gamertag": "g", "replay_dir": str(tmp_path)})
    release.set()
    time.sleep(0.2)
    assert len(started) == 1


def test_replay_endpoint_returns_get_match_replay_result():
    fake_result = {"available": True, "duration_s": 90.0, "players": []}
    with patch.object(server, "get_match_replay", return_value=fake_result) as mocked:
        response = client.get("/api/replay/some-match-id/2")

    assert response.status_code == 200
    assert response.json() == fake_result
    mocked.assert_called_once_with("some-match-id", 2)


def test_replay_endpoint_passes_through_unavailable_result():
    fake_result = {"available": False, "reason": "no stored replay data for this match"}
    with patch.object(server, "get_match_replay", return_value=fake_result):
        response = client.get("/api/replay/some-match-id/0")

    assert response.status_code == 200
    assert response.json() == fake_result


def test_replay_endpoint_rejects_non_integer_round_number():
    response = client.get("/api/replay/some-match-id/not-a-number")
    assert response.status_code == 422


def test_ask_endpoint_passes_gamertag_as_default_username():
    captured = {}

    def fake_answer(question, **kwargs):
        captured.update(kwargs)
        return {"error": None, "rows": [], "sql": None, "retries": 0, "source": "sql"}

    with patch.object(server, "resolve_followup", return_value="how am I doing?"), \
         patch.object(server, "answer", side_effect=fake_answer):
        client.post("/api/ask", json={"question": "how am I doing?", "history": [],
                                      "gamertag": "greasyjam"})

    assert captured["default_username"] == "greasyjam"


def test_reingest_starts_ingestion_without_revalidating_the_gamertag(monkeypatch, tmp_path):
    """After a seed restore discards the ingested rows, the UI restarts ingestion for a
    replay_dir the tester already set up. /api/setup would re-check the gamertag against the
    live API, spending a call on values validated once already and failing outright offline."""
    server._reset_ingest_state_for_tests()
    (tmp_path / "Match-2026-01-01").mkdir()
    seen = []
    monkeypatch.setattr(server.replay_ingest, "sync_replays_with_progress",
                        lambda replay_dir, cb: seen.append(replay_dir))
    def fail(*a, **k):
        raise AssertionError("re-ingest must not call the live API")
    monkeypatch.setattr(server.live_stats, "get_live_stats", fail)

    resp = client.post("/api/reingest", json={"replay_dir": str(tmp_path)})

    assert resp.json() == {"ok": True, "started": True}
    assert seen == [str(tmp_path)]


def test_reingest_does_not_start_a_second_run_while_one_is_going(monkeypatch, tmp_path):
    server._reset_ingest_state_for_tests()
    monkeypatch.setattr(server.replay_ingest, "sync_replays_with_progress",
                        lambda replay_dir, cb: None)
    with server._INGEST_LOCK:
        server._INGEST_STATE["state"] = "running"

    resp = client.post("/api/reingest", json={"replay_dir": str(tmp_path)})

    assert resp.json() == {"ok": True, "started": False}
    server._reset_ingest_state_for_tests()


def test_bootstrap_status_reports_whether_the_restore_replaced_data():
    """The UI restarts ingestion only when a restore discarded rows, never on a first run."""
    assert "replaced" in client.get("/api/bootstrap-status").json()
