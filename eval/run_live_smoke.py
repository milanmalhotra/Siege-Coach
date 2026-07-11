"""
Smoke test for the live-player data path (router.py / live_stats.py / live_client.py).

Two kinds of cases, marked by "mode":
  - "snapshot" (default runner behavior): mocks agent/live_client.py's fetch_* functions to
    return frozen raw API responses from eval/live_fixtures/ instead of hitting the real API.
    Classification, caching, and normalization all still run for real against the frozen data
    -- only the actual HTTP call is faked. This lets most cases check *exact* expected values
    (like run_eval.py does) without going stale when a real player's live stats change, and
    without spending API quota on every run. Refresh fixtures with capture_live_fixtures.py.
  - "canary" (only runs with --live): a small number of cases that hit the real r6data API for
    real, checked structurally (field presence/type, not exact values) rather than by exact
    value, since these exist specifically to catch drift in the real API contract over time,
    not to test our own logic.
  - No "mode" field: the case never touches live_client at all (routing checks, no-identity
    clarifying questions) -- runs unconditionally either way.

Usage:
  python eval/run_live_smoke.py          # snapshot + no-live-call cases only (no API calls)
  python eval/run_live_smoke.py --live   # also runs the real-API canary cases
"""

import argparse
import json
import os
import sys
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path
from typing import List, Dict, Tuple
from unittest.mock import patch

import psycopg2
import psycopg2.extras
from dotenv import load_dotenv

load_dotenv()

ROOT = Path(__file__).parent.parent
CASES_PATH = ROOT / "eval" / "live_cases.json"
RESULTS_DIR = ROOT / "eval" / "results"
FIXTURES_DIR = ROOT / "eval" / "live_fixtures"


def get_conn():
    url = os.getenv("DATABASE_URL", "postgresql://localhost/siege_coach")
    return psycopg2.connect(url)


def run_sql(sql: str) -> List[Dict]:
    conn = get_conn()
    try:
        cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        cur.execute(sql)
        return [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()

TYPE_CHECKS = {
    "string": lambda v: isinstance(v, str),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "bool": lambda v: isinstance(v, bool),
    "object": lambda v: isinstance(v, dict),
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


def _norm(v):
    return json.dumps(v, sort_keys=True, default=str)


def check_expected_answer(rows: List[Dict], expected: List[Dict]) -> Tuple[bool, str]:
    """
    For each expected row, some returned row must contain all of that row's values (subset
    match, like run_eval.py's rows_equal) -- but unlike rows_equal, does NOT require the row
    counts to match exactly, since the live selection step (shape_live_rows) is an LLM call
    and its exact row count is less rigidly predictable than a deterministic SQL query.
    """
    for exp_row in expected:
        exp_vals = {_norm(v) for v in exp_row.values()}
        if not any(exp_vals.issubset({_norm(v) for v in row.values()}) for row in rows):
            return False, f"no returned row contains expected values {exp_row} (got {rows})"
    return True, ""


FORBIDDEN_EXPLANATION_TERMS = ("kost", "trade rate", "utility efficiency", "objective contribution")


def check_evaluation_response(case: dict, result: dict) -> Tuple[bool, str]:
    """Checks an evaluation-type response's "scores"/"explanation" shape, since these cases
    don't return "rows" the way every other live case does. Handles both response shapes:
    a flat single-operator dict (named-operator or single-side questions), and the nested
    {"attacker": ..., "defender": ...} shape (roster-wide questions with no side named)."""
    scores = result.get("scores")
    if not scores:
        return False, "expected a 'scores' dict, got none"

    if "attacker" in scores or "defender" in scores:
        return _check_roster_scores(case, scores, result)

    return _check_flat_scores(case, scores, result)


def _check_flat_scores(case: dict, scores: dict, result: dict) -> Tuple[bool, str]:
    for key, expected_value in case.get("expected_scores", {}).items():
        if scores.get(key) != expected_value:
            return False, f"expected scores['{key}'] == {expected_value!r}, got {scores.get(key)!r}"

    for field, type_name in case.get("required_score_fields", {}).items():
        check = TYPE_CHECKS[type_name]
        if field not in scores:
            return False, f"field '{field}' missing from scores {scores}"
        value = scores[field]
        if value is None or not check(value):
            return False, f"field '{field}' = {value!r} is not a valid '{type_name}'"

    return _check_explanation(case, result)


def _check_roster_scores(case: dict, scores: dict, result: dict) -> Tuple[bool, str]:
    for side_key, expected_side in case.get("expected_scores", {}).items():
        side_scores = scores.get(side_key)
        if expected_side is None:
            if side_scores is not None:
                return False, f"expected scores['{side_key}'] to be None, got {side_scores!r}"
            continue
        if side_scores is None:
            return False, f"expected scores['{side_key}'] to have a value, got None"
        for key, expected_value in expected_side.items():
            if side_scores.get(key) != expected_value:
                return False, (
                    f"expected scores['{side_key}']['{key}'] == {expected_value!r}, "
                    f"got {side_scores.get(key)!r}"
                )

    return _check_explanation(case, result)


def _check_explanation(case: dict, result: dict) -> Tuple[bool, str]:
    explanation = result.get("explanation")
    if not explanation or not isinstance(explanation, str):
        return False, f"expected a non-empty explanation string, got {explanation!r}"

    for term in case.get("explanation_must_mention", []):
        if term.lower() not in explanation.lower():
            return False, f"explanation does not mention {term!r}: {explanation!r}"

    lowered = explanation.lower()
    for forbidden in FORBIDDEN_EXPLANATION_TERMS:
        if forbidden in lowered:
            return False, f"explanation mentions excluded metric {forbidden!r}: {explanation!r}"

    return True, ""


def check_match_detail_response(case: dict, result: dict) -> Tuple[bool, str]:
    """Checks a match-detail response's "match_detail"/"explanation" shape, since these cases
    don't return "rows" the way every other live case does (mirrors check_evaluation_response's
    pattern for the same reason). Deliberately structural, not exact-value: the local replay DB
    is expected to keep growing from normal use, so pinning an exact map/round count would go
    stale the same way the local_db list-mode cases did before their v3.22 re-seed."""
    detail = result.get("match_detail")
    if not detail:
        return False, "expected a 'match_detail' dict, got none"

    expected_map = case.get("expected_map")
    if expected_map and detail.get("map") != expected_map:
        return False, f"expected map {expected_map!r}, got {detail.get('map')!r}"

    expected_min_rounds = case.get("expected_min_rounds")
    rounds = detail.get("rounds", [])
    if expected_min_rounds is not None and len(rounds) < expected_min_rounds:
        return False, f"expected at least {expected_min_rounds} round(s), got {len(rounds)}"

    if case.get("explanation_must_mention") is not None:
        return _check_explanation(case, result)

    return True, ""


def check_case(case: dict, result: dict) -> Tuple[bool, str]:
    expected_source = case.get("expected_source") or (
        "live" if case["expected_intent"] == "live_player" else "sql")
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

    if case.get("check_evaluation"):
        return check_evaluation_response(case, result)

    if case.get("check_match_detail"):
        return check_match_detail_response(case, result)

    rows = result.get("rows") or []
    if not rows:
        return False, "expected at least one row, got none"

    expected_count = case.get("expected_row_count")
    if expected_count is not None and len(rows) != expected_count:
        return False, f"expected exactly {expected_count} rows, got {len(rows)}"

    if case.get("expected_answer") is not None:
        return check_expected_answer(rows, case["expected_answer"])

    return check_required_fields(rows, case.get("required_fields", {}))


def _load_fixture(username: str, api_type: str) -> dict:
    path = FIXTURES_DIR / f"{username.lower()}_uplay_{api_type}.json"
    if not path.exists():
        raise RuntimeError(
            f"No fixture captured for {username}/{api_type} at {path} -- "
            f"run eval/capture_live_fixtures.py to (re)capture it."
        )
    return json.loads(path.read_text())


def run_snapshot_cases(cases: List[dict], answer) -> List[dict]:
    """Runs cases with live_client's fetchers mocked to return frozen fixture data, and the
    local cache-check bypassed so a real cached row never shadows the fixture."""
    import siege_coach_backend.clients.r6data_client as live_client
    import siege_coach_backend.live_stats as live_stats

    with patch.object(live_client, "fetch_stats", lambda u, p, platform_family="pc": _load_fixture(u, "stats")), \
         patch.object(live_client, "fetch_operator_stats", lambda u, p: _load_fixture(u, "operator_stats")), \
         patch.object(live_client, "fetch_account_info", lambda u, p: _load_fixture(u, "account_info")), \
         patch.object(live_client, "fetch_is_banned", lambda u, p: _load_fixture(u, "ban_status")), \
         patch.object(live_client, "fetch_seasons_stats", lambda u, p: _load_fixture(u, "season_history")), \
         patch.object(live_stats, "_get_cached", lambda username, platform, stat_type: None):
        return [_run_one(case, answer) for case in cases]


def _raise_no_api(*args, **kwargs):
    raise AssertionError(
        "local_db case attempted a live API call -- these cases must be 100% local Postgres")


def run_local_db_cases(cases: List[dict], answer) -> List[dict]:
    """Runs cases against the real local replay tables. No fixtures are involved, but every
    live_client fetcher is patched to raise, turning 'match history never touches the external
    API' from a docstring into a hard eval assertion. Cases whose ground truth hasn't been
    seeded yet (seed_sql present, expected_answer absent) are reported as skipped, mirroring
    run_eval.py's SKIP semantics."""
    import siege_coach_backend.clients.r6data_client as live_client

    fetcher_names = ["fetch_stats", "fetch_operator_stats", "fetch_account_info",
                     "fetch_is_banned", "fetch_seasons_stats"]
    results = []
    with ExitStack() as stack:
        for name in fetcher_names:
            stack.enter_context(patch.object(live_client, name, _raise_no_api))
        for case in cases:
            if case.get("seed_sql") and case.get("expected_answer") is None:
                print(f"  [{case['id']}] SKIP -- no expected_answer (run --seed first)")
                results.append({**case, "status": "skipped"})
                continue
            results.append(_run_one(case, answer))
    return results


def seed_local_db_cases():
    """Fills expected_answer/expected_row_count for every local_db case by running its
    hand-written seed_sql (independent ground truth -- never derived from
    get_match_history() itself). Re-run after ingesting new replays."""
    cases = json.loads(CASES_PATH.read_text())
    updated = 0
    for case in cases:
        if case.get("mode") != "local_db" or not case.get("seed_sql"):
            continue
        try:
            rows = run_sql(case["seed_sql"])
            case["expected_answer"] = rows
            case["expected_row_count"] = len(rows)
            updated += 1
            print(f"  [{case['id']}] -> {len(rows)} row(s)")
        except Exception as e:
            print(f"  [{case['id']}] ERROR: {e}")
    CASES_PATH.write_text(json.dumps(cases, indent=2, default=str))
    print(f"\nSeeded {updated} local_db case(s) into {CASES_PATH}")


def _run_one(case: dict, answer) -> dict:
    cid = case["id"]
    print(f"  [{cid}] {case['question'][:60]}...", end=" ", flush=True)
    result = answer(case["question"], narrate=False,
                    default_username=case.get("default_username"))
    ok, detail = check_case(case, result)
    status = "PASS" if ok else f"FAIL: {detail}"
    print(status)
    return {
        **case,
        "status": status,
        "agent_source": result.get("source"),
        "agent_error": result.get("error"),
        "agent_rows": result.get("rows"),
        "agent_scores": result.get("scores"),
        "agent_explanation": result.get("explanation"),
        "live_meta": result.get("live_meta"),
    }


def run_live_smoke(include_canary: bool):
    try:
        from siege_coach_backend.agent import answer
    except ImportError as e:
        print(f"Could not import agent: {e}")
        sys.exit(1)

    all_cases = json.loads(CASES_PATH.read_text())
    no_api_cases = [c for c in all_cases if c.get("mode") is None]
    snapshot_cases = [c for c in all_cases if c.get("mode") == "snapshot"]
    local_db_cases = [c for c in all_cases if c.get("mode") == "local_db"]
    canary_cases = [c for c in all_cases if c.get("mode") == "canary"]

    results = []
    results.extend(_run_one(c, answer) for c in no_api_cases)
    results.extend(run_snapshot_cases(snapshot_cases, answer))
    results.extend(run_local_db_cases(local_db_cases, answer))

    if include_canary:
        results.extend(_run_one(c, answer) for c in canary_cases)
    else:
        print(f"  (skipping {len(canary_cases)} canary case(s) -- pass --live to include them)")

    scored = [r for r in results if r["status"] != "skipped"]
    passed = sum(1 for r in scored if r["status"] == "PASS")
    total = len(scored)
    score = f"{passed}/{total} ({100*passed//total if total else 0}%)"
    print(f"\nLive smoke score: {score}")

    RESULTS_DIR.mkdir(exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_path = RESULTS_DIR / f"live_smoke_{ts}.json"
    out_path.write_text(json.dumps({"score": score, "cases": results}, indent=2, default=str))
    print(f"Results saved to {out_path}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true",
                         help="Also run the real-API canary cases (costs r6data quota)")
    parser.add_argument("--seed", action="store_true",
                        help="Populate expected_answer for local_db cases from their seed_sql")
    args = parser.parse_args()
    if args.seed:
        print("Seeding local_db expected answers from database...")
        seed_local_db_cases()
        return
    run_live_smoke(include_canary=args.live)


if __name__ == "__main__":
    main()
