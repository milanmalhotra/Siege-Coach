"""Unit tests for the router eval's case checker. No LLM calls: classify_intent()'s real
output is stubbed, so these test the assertion logic only."""

from run_router_eval import check_case


def _result(**overrides):
    """A full classify_intent() return value, overridable per test."""
    base = {"intent": "live_player", "usernames": ["GreasyJam"], "platform": None,
            "stat_type": "match_history", "operator": None, "playlist": None,
            "match_count": 3, "mode": "ranked", "map": None, "date_phrase": None,
            "match_offset": None, "evaluation_polarity": None, "season_named": False}
    return {**base, **overrides}


def test_passes_when_every_expected_key_matches():
    case = {"id": "x", "question": "q", "expect": {"intent": "live_player",
                                                   "stat_type": "match_history"}}
    assert check_case(case, _result()) == (True, "")


def test_ignores_fields_the_case_does_not_pin():
    # The point of the subset assertion: match_count and mode are set, but unpinned.
    case = {"id": "x", "question": "q", "expect": {"intent": "live_player"}}
    ok, detail = check_case(case, _result())
    assert ok and detail == ""


def test_fails_and_names_the_mismatched_key():
    case = {"id": "x", "question": "q", "expect": {"intent": "historical"}}
    ok, detail = check_case(case, _result())
    assert not ok
    assert "intent" in detail and "historical" in detail and "live_player" in detail


def test_reports_every_mismatch_not_just_the_first():
    case = {"id": "x", "question": "q",
            "expect": {"intent": "historical", "stat_type": None, "map": "Border"}}
    ok, detail = check_case(case, _result())
    assert not ok
    assert "intent" in detail and "stat_type" in detail and "map" in detail


def test_an_expected_none_is_asserted_not_skipped():
    # Pinning a field to null is how a case says "this filter must NOT be invented",
    # so a null expectation has to be checked like any other value.
    case = {"id": "x", "question": "q", "expect": {"map": None}}
    assert check_case(case, _result(map=None)) == (True, "")
    ok, _ = check_case(case, _result(map="Border"))
    assert not ok


def test_a_missing_key_in_the_result_is_a_mismatch_not_a_pass():
    case = {"id": "x", "question": "q", "expect": {"intent": "historical"}}
    ok, _ = check_case(case, {})
    assert not ok
