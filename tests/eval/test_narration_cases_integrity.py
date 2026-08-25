"""Ground-truth invariants for eval/narration_cases.json (mirrors test_cases_integrity.py's
role for cases.json): structural checks only, no LLM calls."""

import json
from pathlib import Path

CASES_PATH = Path(__file__).parent.parent.parent / "eval" / "narration_cases.json"


def _cases():
    return json.loads(CASES_PATH.read_text(encoding="utf-8"))


def test_case_ids_are_unique():
    ids = [c["id"] for c in _cases()]
    assert len(ids) == len(set(ids))


def test_every_case_has_question_and_nonempty_rows():
    for case in _cases():
        assert case["question"].strip()
        assert isinstance(case["rows"], list) and len(case["rows"]) > 0


def test_subset_case_exceeds_narration_row_cap():
    from siege_coach_backend.agents.narration import NARRATION_MAX_ROWS
    subset_cases = [c for c in _cases() if c["id"] == "subset_note_many_rows"]
    assert len(subset_cases) == 1
    assert len(subset_cases[0]["rows"]) > NARRATION_MAX_ROWS


def test_two_win_rate_case_pins_the_note_the_live_agent_actually_sends():
    # The case is only evidence about production if it carries production's own note verbatim.
    from siege_coach_backend.agents.live import OPERATOR_STATS_NARRATION_NOTE
    case = next(c for c in _cases() if c["id"] == "operator_two_win_rates_named")
    assert case["context_note"] == OPERATOR_STATS_NARRATION_NOTE


def test_must_mention_terms_exist_in_case_rows_or_question():
    # A must_mention term the data cannot support would make the case unpassable. The
    # context_note counts too: it's part of what the model is told, and a unit word like
    # "degrees" can live only there, never in a column name.
    for case in _cases():
        haystack = (json.dumps(case["rows"]) + case["question"]
                    + (case.get("context_note") or "")).lower()
        for term in case.get("must_mention", []):
            assert term.lower() in haystack, f"{case['id']}: {term!r} not in rows/question/context_note"


def test_must_not_mention_terms_do_not_appear_in_case_rows():
    # A forbidden term already sitting in the frozen rows would make the case unpassable,
    # since the model could echo it back honestly.
    for case in _cases():
        haystack = json.dumps(case["rows"]).lower()
        for term in case.get("must_not_mention", []):
            assert term.lower() not in haystack, f"{case['id']}: {term!r} present in rows"
