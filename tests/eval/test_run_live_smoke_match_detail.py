import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "eval"))

from run_live_smoke import check_match_detail_response

DETAIL_RESULT = {
    "source": "replay_match_detail", "error": None,
    "match_detail": {
        "match_id": "m1", "map": "Bank", "mode": "QuickMatchBomb",
        "rounds": [{"round_number": 0}, {"round_number": 1}],
    },
    "explanation": "You won convincingly on Bank.",
}


def test_check_match_detail_passes_with_matching_min_rounds():
    case = {"expected_min_rounds": 1}
    ok, detail = check_match_detail_response(case, DETAIL_RESULT)
    assert ok, detail


def test_check_match_detail_fails_when_no_match_detail_present():
    ok, detail = check_match_detail_response({}, {"match_detail": None})
    assert not ok
    assert "match_detail" in detail


def test_check_match_detail_fails_below_min_rounds():
    case = {"expected_min_rounds": 5}
    ok, detail = check_match_detail_response(case, DETAIL_RESULT)
    assert not ok
    assert "at least 5" in detail


def test_check_match_detail_checks_expected_map_when_given():
    case = {"expected_map": "Chalet"}
    ok, detail = check_match_detail_response(case, DETAIL_RESULT)
    assert not ok
    assert "Chalet" in detail
