"""Unit tests for eval/run_live_smoke.py's checker logic. The runner lives outside the
agent/ package, so it's loaded by file path rather than plain import."""

import importlib.util
from pathlib import Path
from unittest.mock import patch

_PATH = Path(__file__).parent.parent / "eval" / "run_live_smoke.py"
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
    import sys
    sys.path.insert(0, str(_PATH.parent.parent / "agent"))
    import live_client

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


def test_local_db_unseeded_case_is_skipped():
    def fake_answer(question, narrate=True, default_username=None):
        raise AssertionError("answer() must not run for an unseeded case")

    case = {"id": "x", "question": "q", "mode": "local_db",
            "expected_intent": "live_player", "expect_error": False,
            "seed_sql": "SELECT 1"}
    results = rls.run_local_db_cases([case], fake_answer)
    assert results[0]["status"] == "skipped"


def test_seed_local_db_cases_writes_expected_answer_and_count(tmp_path, monkeypatch):
    cases = [
        {"id": "a", "mode": "local_db", "seed_sql": "SELECT x", "expect_error": False},
        {"id": "b", "mode": "snapshot", "expected_answer": [{"y": 1}]},
    ]
    cases_path = tmp_path / "cases.json"
    import json
    cases_path.write_text(json.dumps(cases))
    monkeypatch.setattr(rls, "CASES_PATH", cases_path)
    monkeypatch.setattr(rls, "run_sql", lambda sql: [{"map": "Chalet", "kills": 11}])

    rls.seed_local_db_cases()

    reread = json.loads(cases_path.read_text())
    assert reread[0]["expected_answer"] == [{"map": "Chalet", "kills": 11}]
    assert reread[0]["expected_row_count"] == 1
    assert "expected_answer" not in reread[1] or reread[1]["expected_answer"] == [{"y": 1}]
