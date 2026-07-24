"""Unit tests for eval/run_live_smoke.py's checker logic. The runner lives outside the
siege_coach_backend/ package, so it's loaded by file path rather than plain import."""

import importlib.util
from pathlib import Path
from unittest.mock import patch

_PATH = Path(__file__).parent.parent.parent / "eval" / "run_live_smoke.py"
_SPEC = importlib.util.spec_from_file_location("run_live_smoke", _PATH)
rls = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(rls)


def _result(**overrides):
    base = {"source": "live", "error": None, "rows": [{"kills": 1, "deaths": 2}]}
    base.update(overrides)
    return base


def test_check_case_default_source_inference_unchanged():
    case = {"expected_intent": "live_player", "expect_error": False}
    ok, _ = rls.check_case(case, _result())
    assert ok


def test_check_case_expected_source_overrides_inference():
    case = {"expected_intent": "live_player", "expect_error": False,
            "expected_source": "replay_match_history"}
    ok, detail = rls.check_case(case, _result(source="live"))
    assert not ok and "replay_match_history" in detail
    ok, _ = rls.check_case(case, _result(source="replay_match_history"))
    assert ok


def test_check_case_expected_row_count_enforced():
    case = {"expected_intent": "live_player", "expect_error": False,
            "expected_row_count": 2}
    ok, detail = rls.check_case(case, _result())  # 1 row
    assert not ok and "expected exactly 2 rows" in detail
    two_rows = _result(rows=[{"kills": 1}, {"kills": 2}])
    ok, _ = rls.check_case(case, two_rows)
    assert ok


def test_check_case_row_count_absent_keeps_subset_semantics():
    case = {"expected_intent": "live_player", "expect_error": False,
            "expected_answer": [{"kills": 1}]}
    three_rows = _result(rows=[{"kills": 1}, {"kills": 5}, {"kills": 9}])
    ok, _ = rls.check_case(case, three_rows)
    assert ok  # no count gate when the field is absent


def test_run_one_forwards_default_username():
    captured = {}

    def fake_answer(question, narrate=True, default_username=None):
        captured["default_username"] = default_username
        return _result()

    case = {"id": "x", "question": "What's my K/D?", "expected_intent": "live_player",
            "expect_error": False, "default_username": "GreasyJam"}
    rls._run_one(case, fake_answer)
    assert captured["default_username"] == "GreasyJam"


def test_run_one_passes_none_when_no_default_username():
    captured = {}

    def fake_answer(question, narrate=True, default_username=None):
        captured["default_username"] = default_username
        return _result()

    case = {"id": "x", "question": "q", "expected_intent": "live_player",
            "expect_error": False}
    rls._run_one(case, fake_answer)
    assert captured["default_username"] is None


def test_local_db_cases_patch_fetchers_to_raise(tmp_path):
    """Inside run_local_db_cases, any live_client fetcher call must raise -- the
    'match history never touches the external API' contract as a hard assertion."""
    import siege_coach_backend.clients.r6data_client as live_client

    seen = {}

    def fake_answer(question, narrate=True, default_username=None):
        try:
            live_client.fetch_stats("GreasyJam", "uplay")
            seen["raised"] = False
        except AssertionError:
            seen["raised"] = True
        return {"source": "replay_match_history", "error": None, "rows": [{"kills": 1}]}

    case = {"id": "x", "question": "q", "mode": "local_db",
            "expected_intent": "live_player", "expected_source": "replay_match_history",
            "expect_error": False, "expected_answer": [{"kills": 1}]}
    rls.run_local_db_cases([case], fake_answer)
    assert seen["raised"] is True


def test_local_db_case_computes_expected_answer_live(monkeypatch):
    """A case with seed_sql gets expected_answer/expected_row_count computed fresh from the
    DB immediately before running -- never a frozen value -- so it can't go stale as the local
    replay DB grows between eval runs (issue #73, the recurring drift class)."""
    monkeypatch.setattr(rls, "run_sql", lambda sql: [{"map": "Chalet", "kills": 11}])

    def fake_answer(question, narrate=True, default_username=None):
        return {"source": "replay_match_history", "error": None,
                "rows": [{"map": "Chalet", "kills": 11}]}

    case = {"id": "x", "question": "q", "mode": "local_db",
            "expected_intent": "live_player", "expected_source": "replay_match_history",
            "expect_error": False, "seed_sql": "SELECT map, kills FROM whatever"}
    results = rls.run_local_db_cases([case], fake_answer)
    assert results[0]["status"] == "PASS"
    assert results[0]["expected_row_count"] == 1


def test_local_db_case_fails_when_live_answer_diverges(monkeypatch):
    """Confirms the live-computed ground truth is actually enforced, not just attached."""
    monkeypatch.setattr(rls, "run_sql", lambda sql: [{"map": "Chalet", "kills": 11}])

    def fake_answer(question, narrate=True, default_username=None):
        return {"source": "replay_match_history", "error": None,
                "rows": [{"map": "Coastline", "kills": 3}]}

    case = {"id": "x", "question": "q", "mode": "local_db",
            "expected_intent": "live_player", "expected_source": "replay_match_history",
            "expect_error": False, "seed_sql": "SELECT map, kills FROM whatever"}
    results = rls.run_local_db_cases([case], fake_answer)
    assert results[0]["status"].startswith("FAIL")
