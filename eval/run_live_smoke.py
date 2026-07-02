"""
Structural smoke test for the live-player data path (router.py / live_stats.py / live_client.py).

Unlike run_eval.py, this does NOT compare against a fixed expected answer -- a live player's
rank, K/D, and level change over time, so there's no stable ground truth to seed. Instead each
case in live_cases.json declares what the *shape* of a correct answer must look like: which
intent it should route to, whether an error is expected, and which fields must be present on
the returned rows with which types.

Runs real (or cached) calls against the r6data API -- this consumes API quota on a cache miss.
Kept as a separate score from the 39-case historical eval on purpose.

Usage:
  python eval/run_live_smoke.py
"""

import json
import sys
from datetime import datetime
from pathlib import Path
from typing import List, Dict, Tuple

ROOT = Path(__file__).parent.parent
CASES_PATH = ROOT / "eval" / "live_cases.json"
RESULTS_DIR = ROOT / "eval" / "results"

TYPE_CHECKS = {
    "string": lambda v: isinstance(v, str),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "bool": lambda v: isinstance(v, bool),
}


def check_required_fields(rows: List[Dict], required_fields: Dict[str, str]) -> Tuple[bool, str]:
    for field, type_name in required_fields.items():
        check = TYPE_CHECKS[type_name]
        for row in rows:
            if field not in row:
                return False, f"field '{field}' missing from row {row}"
            value = row[field]
            if value is None or not check(value):
                return False, f"field '{field}' = {value!r} is not a valid '{type_name}'"
    return True, ""


def check_case(case: dict, result: dict) -> Tuple[bool, str]:
    expected_source = "live" if case["expected_intent"] == "live_player" else "sql"
    actual_source = result.get("source")
    if actual_source != expected_source:
        return False, f"expected source '{expected_source}', got '{actual_source}'"

    error = result.get("error")
    if case["expect_error"]:
        if not error:
            return False, "expected an error, got none"
        error_contains = case.get("error_contains")
        if error_contains and error_contains.lower() not in error.lower():
            return False, f"error {error!r} does not contain {error_contains!r}"
        return True, ""

    if error:
        return False, f"unexpected error: {error}"

    rows = result.get("rows") or []
    if not rows:
        return False, "expected at least one row, got none"

    return check_required_fields(rows, case.get("required_fields", {}))


def run_live_smoke():
    sys.path.insert(0, str(ROOT / "agent"))
    try:
        from agent import answer
    except ImportError as e:
        print(f"Could not import agent: {e}")
        sys.exit(1)

    cases = json.loads(CASES_PATH.read_text())
    results = []
    passed = 0

    for case in cases:
        cid = case["id"]
        print(f"  [{cid}] {case['question'][:60]}...", end=" ", flush=True)
        result = answer(case["question"])
        ok, detail = check_case(case, result)
        status = "PASS" if ok else f"FAIL: {detail}"
        if ok:
            passed += 1
        print(status)
        results.append({
            **case,
            "status": status,
            "agent_source": result.get("source"),
            "agent_error": result.get("error"),
            "agent_rows": result.get("rows"),
            "live_meta": result.get("live_meta"),
        })

    total = len(cases)
    score = f"{passed}/{total} ({100*passed//total if total else 0}%)"
    print(f"\nLive smoke score: {score}")

    RESULTS_DIR.mkdir(exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_path = RESULTS_DIR / f"live_smoke_{ts}.json"
    out_path.write_text(json.dumps({"score": score, "cases": results}, indent=2, default=str))
    print(f"Results saved to {out_path}")


if __name__ == "__main__":
    run_live_smoke()
