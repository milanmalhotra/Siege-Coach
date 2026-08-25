"""Unit tests for the narration eval's case checker. No LLM calls: check_case takes an
already-produced narration string, so these test the assertion logic only."""

from run_narration_eval import check_case


def _case(**overrides):
    base = {"id": "x", "question": "q", "rows": [{"kd_ratio": 1.0}], "must_mention": []}
    return {**base, **overrides}


def test_passes_when_no_forbidden_term_appears():
    case = _case(must_not_mention=["grade", "score"])
    ok, detail = check_case(case, "Your K/D sits at 1.0.")
    assert ok and detail == ""


def test_fails_and_names_the_forbidden_term_on_a_hit():
    case = _case(must_not_mention=["grade", "score"])
    ok, detail = check_case(case, "That's a solid score overall.")
    assert not ok
    assert "score" in detail


def test_must_not_mention_check_is_case_insensitive():
    case = _case(must_not_mention=["percentile"])
    ok, detail = check_case(case, "You rank in the 90th PERCENTILE.")
    assert not ok
    assert "percentile" in detail


def test_absent_must_not_mention_key_does_not_fail_the_case():
    case = _case()
    ok, detail = check_case(case, "Your K/D sits at 1.0.")
    assert ok and detail == ""


def test_word_boundary_term_does_not_trip_on_a_longer_word():
    # "score" forbids the grading word, not every word containing it.
    case = _case(must_not_mention=["score"])
    ok, detail = check_case(case, "You scored on 1.0 of your rounds.")
    assert ok and detail == ""


def test_non_word_term_still_matches_as_a_substring():
    case = _case(must_not_mention=["/10"])
    ok, detail = check_case(case, "Call it 1.0/10 overall.")
    assert not ok
    assert "/10" in detail
