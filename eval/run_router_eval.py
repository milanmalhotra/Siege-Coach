"""
Router eval: the sixth suite.

Every question's fate is decided by classify_intent(), and until this suite existed nothing
measured it directly. The SQL suite catches a misrouted historical question only because the
SQL never runs, the live smoke suite catches live_player routing only as a side effect of
calling the real answer(). out_of_scope had two cases before this suite, both trivially
off-topic, so the scope boundary went untested in either direction. That is the gap that
matters most: a wrongly refused question tells the user their data does not exist when it does.

Each case pins a question to the classify_intent() fields that must hold for it, as a SUBSET
of the returned dict rather than the whole thing. Every case pins "intent"; live_player cases
also pin "stat_type"; a case written to exercise one filter pins that field alone. Unpinned
fields are ignored, so a case fails on what it was written to test instead of on an unrelated
null, and adding a field to the classifier does not invalidate the case file.

This calls classify_intent() directly, before any SQL generation or live API call happens.
Real LLM calls, no mocking, same as the narration and retrieval suites.

Usage: venv/Scripts/python eval/run_router_eval.py
"""

import json
from collections import Counter
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

from siege_coach_backend.router import classify_intent  # noqa: E402

ROOT = Path(__file__).parent.parent
CASES_PATH = ROOT / "eval" / "router_cases.json"
RESULTS_DIR = ROOT / "eval" / "results"


def check_case(case: dict, result: dict) -> tuple:
    mismatches = [f"{key}: expected {want!r}, got {result.get(key)!r}"
                  for key, want in case["expect"].items()
                  if result.get(key) != want]
    if mismatches:
        return False, "; ".join(mismatches)
    return True, ""


def run():
    cases = json.loads(CASES_PATH.read_text(encoding="utf-8"))
    results = []
    passed = 0
    by_intent = Counter()
    by_intent_passed = Counter()

    for case in cases:
        cid = case["id"]
        expected_intent = case["expect"].get("intent", "unpinned")
        by_intent[expected_intent] += 1
        print(f"  [{cid}] {case['question'][:60]}...", end=" ", flush=True)
        try:
            result = classify_intent(case["question"])
            ok, detail = check_case(case, result)
            status = "PASS" if ok else f"FAIL: {detail}"
        except Exception as e:
            result = None
            status = f"ERROR: {e}"
            ok = False
        if ok:
            passed += 1
            by_intent_passed[expected_intent] += 1
        print(status)
        results.append({**case, "status": status, "classified": result})

    total = len(cases)
    score = f"{passed}/{total} ({100 * passed // total if total else 0}%)"
    print(f"\nRouter eval score: {score}")

    # Broken out by expected intent because an aggregate score hides the failure that matters
    # most: out_of_scope is the smallest group and the only one whose errors refuse real data.
    breakdown = {}
    for intent, count in sorted(by_intent.items()):
        breakdown[intent] = f"{by_intent_passed[intent]}/{count}"
        print(f"  {intent}: {breakdown[intent]}")

    RESULTS_DIR.mkdir(exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_path = RESULTS_DIR / f"router_eval_{ts}.json"
    out_path.write_text(
        json.dumps({"score": score, "by_intent": breakdown, "cases": results},
                   indent=2, default=str),
        encoding="utf-8")
    print(f"Results saved to {out_path}")


if __name__ == "__main__":
    run()
