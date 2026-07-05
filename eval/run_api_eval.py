"""
API-layer eval for the FastAPI backend (agent/server.py) -- the third eval suite.

Drives the app in-process via FastAPI's TestClient: no uvicorn, no port. Two standing
harness rules (design: docs/superpowers/specs/2026-07-05-eval-expansion-design.md):
  1. The r6data boundary is always patched. /api/setup's gamertag validation runs against
     canned success/failure responses; /api/ask's live path runs against the frozen
     fixtures in eval/live_fixtures/. No real API call is ever made, no quota spent.
  2. Ingestion never runs for real. sync_replays_with_progress is always replaced with a
     controllable fake, so no background thread ever writes to the real database.

Scenario types (the "scenario" field of each case in api_cases.json):
  setup_validation -- POST /api/setup with a chosen mix of valid/invalid inputs; checks
                      ok + the field-level error copy exactly (the mockups' strings).
  setup_flow       -- happy-path setup with a gated fake ingestion; checks the
                      running -> done progression, the final counters, and that a second
                      setup call while running does NOT start a second ingestion.
  setup_error      -- the fake ingestion dies mid-run; /api/ingest-status must surface
                      state "error", never poll "running" forever (the v3.19 fix-cycle bug).
  ask              -- POST /api/ask with a gamertag; the REAL router/LLM runs against the
                      frozen fixtures -- this is what makes it an eval case rather than a
                      pytest duplicate (tests/test_server.py mocks answer() entirely).
                      Note: /api/ask narrates by design, so each ask case costs one extra
                      LLM call vs. the live smoke suite's narrate=False cases.

Usage: venv/Scripts/python eval/run_api_eval.py
"""

import json
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / "agent"))

import server  # noqa: E402
import live_client  # noqa: E402
import live_stats  # noqa: E402

from run_live_smoke import (  # noqa: E402  -- same directory (sys.path[0] when run as a script)
    check_expected_answer, check_required_fields, _load_fixture,
)

CASES_PATH = ROOT / "eval" / "api_cases.json"
RESULTS_DIR = ROOT / "eval" / "results"

client = TestClient(server.app)

GOOD_STATS = {"rows": [{"kills": 1}], "error": None}
BAD_STATS = {"rows": [], "error": "player not found"}


def _wait_for_state(target: str, timeout_s: float = 5.0) -> dict:
    """Polls /api/ingest-status until state == target or timeout; returns the last status."""
    deadline = time.monotonic() + timeout_s
    status = client.get("/api/ingest-status").json()
    while status["state"] != target and time.monotonic() < deadline:
        time.sleep(0.02)
        status = client.get("/api/ingest-status").json()
    return status


def run_setup_validation(case: dict):
    stats = GOOD_STATS if case["gamertag_valid"] else BAD_STATS
    folders = ["fake_match_folder"] if case["folder_valid"] else []
    with patch.object(server.live_stats, "get_live_stats", lambda u, p, s: dict(stats)), \
         patch.object(server.replay_ingest, "scan_match_folders", lambda path: list(folders)), \
         patch.object(server.replay_ingest, "sync_replays_with_progress",
                      lambda replay_dir, cb: None):
        resp = client.post("/api/setup", json={
            "gamertag": case["gamertag"], "replay_dir": case["replay_dir"]})
        body = resp.json()
        if body["ok"]:
            _wait_for_state("done")  # drain the (fake, no-op) ingestion before the next case
    if body != case["expected_response"]:
        return False, f"expected {case['expected_response']}, got {body}"
    return True, ""


SCENARIOS = {
    "setup_validation": run_setup_validation,
}


def main():
    cases = json.loads(CASES_PATH.read_text())
    results = []
    for case in cases:
        print(f"  [{case['id']}] ({case['scenario']})...", end=" ", flush=True)
        server._reset_ingest_state_for_tests()
        try:
            ok, detail = SCENARIOS[case["scenario"]](case)
        except Exception as e:
            ok, detail = False, f"harness exception: {e!r}"
        status = "PASS" if ok else f"FAIL: {detail}"
        print(status)
        results.append({**case, "status": status})

    passed = sum(1 for r in results if r["status"] == "PASS")
    total = len(results)
    score = f"{passed}/{total} ({100*passed//total if total else 0}%)"
    print(f"\nAPI eval score: {score}")

    RESULTS_DIR.mkdir(exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_path = RESULTS_DIR / f"api_eval_{ts}.json"
    out_path.write_text(json.dumps({"score": score, "cases": results}, indent=2, default=str))
    print(f"Results saved to {out_path}")


if __name__ == "__main__":
    main()
