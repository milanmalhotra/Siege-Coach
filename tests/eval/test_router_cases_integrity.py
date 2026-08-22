"""Ground-truth invariants for eval/router_cases.json (mirrors test_cases_integrity.py's role
for cases.json): structural checks only, no LLM calls.

The point of these is drift: a case file that pins a field the classifier no longer returns, or
a stat_type the prompt no longer defines, fails silently as a wrong answer rather than loudly as
a broken case.
"""

import json
from pathlib import Path
from unittest import mock

CASES_PATH = Path(__file__).parent.parent.parent / "eval" / "router_cases.json"

INTENTS = {"historical", "live_player", "out_of_scope"}
PLAYLISTS = {"ranked", "quick-match", "standard", "event", "arcade", "dual-front"}


def _cases():
    return json.loads(CASES_PATH.read_text(encoding="utf-8"))


def _classify_fields():
    """Every key classify_intent() returns, read off its own fallback path so this set cannot
    drift from the code. No LLM call: the fallback is what runs when ask_model raises."""
    from siege_coach_backend import router

    with mock.patch.object(router, "ask_model", side_effect=RuntimeError("no network in tests")):
        return set(router.classify_intent("anything").keys())


def test_case_ids_are_unique():
    ids = [c["id"] for c in _cases()]
    assert len(ids) == len(set(ids))


def test_every_case_has_a_question_and_a_nonempty_expect():
    for case in _cases():
        assert case["question"].strip(), case["id"]
        assert isinstance(case["expect"], dict) and case["expect"], case["id"]


def test_every_expect_key_is_a_field_classify_intent_returns():
    classify_fields = _classify_fields()
    for case in _cases():
        unknown = set(case["expect"]) - classify_fields
        assert not unknown, f"{case['id']} pins unknown field(s): {sorted(unknown)}"


def test_every_case_pins_intent_to_a_legal_value():
    for case in _cases():
        intent = case["expect"].get("intent")
        assert intent in INTENTS, f"{case['id']}: {intent!r}"


def test_every_live_player_case_also_pins_stat_type():
    # The suite's design: intent alone is too coarse for the live path, where the twelve-way
    # stat_type taxonomy is most of what the prompt spends its length on.
    for case in _cases():
        if case["expect"]["intent"] == "live_player":
            assert "stat_type" in case["expect"], case["id"]


def test_every_pinned_stat_type_is_defined_in_the_classifier_prompt():
    # The drift check: a case pinning a stat_type the prompt dropped would fail as a wrong
    # answer, pointing at the classifier instead of at the stale case.
    from siege_coach_backend.router import CLASSIFY_SYSTEM_PROMPT

    for case in _cases():
        stat_type = case["expect"].get("stat_type")
        if stat_type is not None:
            assert f'"{stat_type}"' in CLASSIFY_SYSTEM_PROMPT, f"{case['id']}: {stat_type!r}"


def test_pinned_playlist_and_mode_use_normalized_spellings():
    for case in _cases():
        for field in ("playlist", "mode"):
            value = case["expect"].get(field)
            if value is not None:
                assert value in PLAYLISTS, f"{case['id']}: {field}={value!r}"


def test_all_three_intents_are_represented():
    covered = {c["expect"]["intent"] for c in _cases()}
    assert covered == INTENTS


def test_non_live_cases_never_pin_a_stat_type():
    # stat_type is null by contract for both non-live intents; pinning one would encode an
    # expectation the prompt explicitly forbids.
    for case in _cases():
        if case["expect"]["intent"] != "live_player":
            assert case["expect"].get("stat_type") in (None,), case["id"]
