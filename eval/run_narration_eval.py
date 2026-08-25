"""
Narration eval (issue #121): the fourth suite. Both older per-version suites run
narrate=False, so narration -- the only content in the chat bubble -- had 0% coverage.

Each case holds frozen inline rows + a question. narrate_rows() runs for REAL (real
ask_model call, temperature 1.0); no DB, no fixtures, no mocking. A case passes when:
  1. narrate_rows returns a non-None narration. Since the #121 numeric guard folds any
     narration containing an unmatched number into None, a None here means either the
     model produced a bad narration or the guard over-rejected -- both are failures this
     suite exists to measure.
  2. Every "must_mention" substring appears case-insensitively in the narration.
  3. No "must_not_mention" term appears in the narration (optional key; a case with nothing
     forbidden to say omits it). A term made only of word characters must match on a word
     boundary, so forbidding "score" does not trip on "scored"; a term carrying anything else,
     such as "/10", is matched as a case-insensitive substring.
  4. Belt-and-suspenders: the runner independently re-checks the numeric guard's
     invariant (every stated number is in the allowed set) and fails the case if
     narrate_rows somehow returned prose that violates it.

Usage: venv/Scripts/python eval/run_narration_eval.py
"""

import json
import re
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

from siege_coach_backend.agents.narration import (  # noqa: E402
    narrate_rows,
    _allowed_numbers,
    _extract_numbers,
    NARRATION_MAX_ROWS,
)

ROOT = Path(__file__).parent.parent
CASES_PATH = ROOT / "eval" / "narration_cases.json"
RESULTS_DIR = ROOT / "eval" / "results"


def _numbers_ok(narration: str, case: dict) -> bool:
    shown = case["rows"][:NARRATION_MAX_ROWS]
    allowed = _allowed_numbers(shown, len(case["rows"]), case["question"])
    for n in _extract_numbers(narration):
        if not any(
            abs(n - v) < 1e-9 or any(abs(n - round(v, d)) < 1e-9 for d in (0, 1, 2))
            for v in allowed
        ):
            return False
    return True


def _mentions_forbidden(narration: str, term: str) -> bool:
    """A word-character term matches only on a word boundary, so "score" does not trip on
    "scored"; anything else, such as "/10", stays a case-insensitive substring."""
    if re.fullmatch(r"\w+", term):
        return re.search(r"\b" + re.escape(term) + r"\b", narration, re.IGNORECASE) is not None
    return term.lower() in narration.lower()


def check_case(case: dict, narration) -> tuple:
    if narration is None:
        return False, "narrate_rows returned None (model failure or #121 guard rejection)"
    for term in case.get("must_mention", []):
        if term.lower() not in narration.lower():
            return False, f"narration does not mention {term!r}: {narration!r}"
    for term in case.get("must_not_mention", []):
        if _mentions_forbidden(narration, term):
            return False, f"narration mentions forbidden term {term!r}: {narration!r}"
    if not _numbers_ok(narration, case):
        return False, f"narration states a number outside the allowed set: {narration!r}"
    return True, ""


def run():
    cases = json.loads(CASES_PATH.read_text(encoding="utf-8"))
    results = []
    passed = 0
    for case in cases:
        cid = case["id"]
        print(f"  [{cid}] {case['question'][:60]}...", end=" ", flush=True)
        narration = narrate_rows(case["question"], case["rows"],
                                 context_note=case.get("context_note"))
        ok, detail = check_case(case, narration)
        status = "PASS" if ok else f"FAIL: {detail}"
        if ok:
            passed += 1
        print(status)
        results.append({**case, "status": status, "narration": narration})

    total = len(cases)
    score = f"{passed}/{total} ({100 * passed // total if total else 0}%)"
    print(f"\nNarration eval score: {score}")

    RESULTS_DIR.mkdir(exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_path = RESULTS_DIR / f"narration_eval_{ts}.json"
    out_path.write_text(json.dumps({"score": score, "cases": results}, indent=2, default=str),
                        encoding="utf-8")
    print(f"Results saved to {out_path}")


if __name__ == "__main__":
    run()
