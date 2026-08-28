"""
API-layer eval for the FastAPI backend (siege_coach_backend/server.py) -- the third eval suite.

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
  replay_endpoint  -- GET /api/replay/{match_id}/{round_number} against the REAL database,
                      unmocked -- this is what makes it an eval case rather than a
                      pytest duplicate (tests/test_server.py mocks get_match_replay()
                      entirely). Proves the never-raise contract holds end-to-end for an
                      unknown match_id (no 404/500), not just at the unit level.

Usage: venv/Scripts/python eval/run_api_eval.py
"""

import json
import sys
import threading
import os
import tempfile
import time
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

ROOT = Path(__file__).parent.parent
import siege_coach_backend.server as server  # noqa: E402
import siege_coach_backend.clients.r6data_client as live_client  # noqa: E402
import siege_coach_backend.data.live_stats as live_stats  # noqa: E402

from eval_helpers import (  # noqa: E402  -- same directory (sys.path[0] when run as a script)
    check_expected_answer, check_required_fields, _load_fixture, frozen_live_api,
    json_default,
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


def run_setup_flow(case: dict):
    """Happy path + double-start guard in one flow: the fake ingestion blocks on an Event
    so the 'running' window is deterministic, a second setup call lands inside it, then the
    fake finishes and the final status must carry its exact counters."""
    release = threading.Event()
    sync_calls = []
    done = None  # set inside try on the happy path; used in finally to avoid a double-wait

    def fake_sync(replay_dir, cb):
        sync_calls.append(replay_dir)
        cb({"matches_done": 0, "matches_total": 2, "rounds_ingested": 0})
        release.wait(timeout=5)
        cb({"matches_done": 2, "matches_total": 2, "rounds_ingested": 18})

    payload = {"gamertag": "GreasyJam", "replay_dir": "C:/fake/replays"}
    with patch.object(server.live_stats, "get_live_stats", lambda u, p, s: dict(GOOD_STATS)), \
         patch.object(server.replay_ingest, "scan_match_folders", lambda path: ["fake"]), \
         patch.object(server.replay_ingest, "sync_replays_with_progress", fake_sync):
        try:
            first = client.post("/api/setup", json=payload).json()
            if not first["ok"]:
                return False, f"happy-path setup failed validation: {first}"
            running = client.get("/api/ingest-status").json()
            if running["state"] != "running":
                return False, f"expected state 'running' right after setup, got {running}"
            second = client.post("/api/setup", json=payload).json()
            release.set()
            done = _wait_for_state("done")
        finally:
            # No matter which path above returned (or raised), make sure the fake's
            # daemon thread is unblocked and has finished mutating _INGEST_STATE
            # before the next case starts -- otherwise it can land mid-flight and
            # pollute a later case (the finding this fix addresses).
            release.set()
            if done is None:
                _wait_for_state("done", timeout_s=2.0)
    if len(sync_calls) != 1:
        return False, f"expected exactly 1 ingestion run despite 2 setup calls, got {len(sync_calls)}"
    if not second["ok"]:
        return False, f"second setup call during 'running' reported failure: {second}"
    if done != case["expected_final_status"]:
        return False, f"expected final status {case['expected_final_status']}, got {done}"
    return True, ""


def run_setup_error(case: dict):
    """A dying ingestion must surface state 'error' -- the UI polls this endpoint and must
    never spin on 'running' forever (the reachable-error-state fix cycle from v3.19)."""
    def dying_sync(replay_dir, cb):
        cb({"matches_done": 0, "matches_total": 3, "rounds_ingested": 0})
        raise RuntimeError("replay parser exploded")

    with patch.object(server.live_stats, "get_live_stats", lambda u, p, s: dict(GOOD_STATS)), \
         patch.object(server.replay_ingest, "scan_match_folders", lambda path: ["fake"]), \
         patch.object(server.replay_ingest, "sync_replays_with_progress", dying_sync):
        resp = client.post("/api/setup", json={
            "gamertag": "GreasyJam", "replay_dir": "C:/fake/replays"}).json()
        if not resp["ok"]:
            return False, f"setup unexpectedly failed validation: {resp}"
        status = _wait_for_state("error")
    if status["state"] != "error":
        return False, f"expected state 'error' after a dying ingestion, got {status}"
    return True, ""


def run_ask(case: dict):
    """POST /api/ask with the chat UI's signed-in gamertag. live_client is patched to the
    frozen fixtures and the cache check is bypassed (exactly like run_live_smoke.py's
    snapshot mode), but the router/backfill/shaping LLM steps all run for real -- through
    the actual HTTP request path, resolve_followup included (empty history -> zero-LLM skip)."""
    with frozen_live_api(live_client, live_stats):
        resp = client.post("/api/ask", json={
            "question": case["question"], "gamertag": case.get("gamertag")})
    result = resp.json()
    if result.get("source") != case["expected_source"]:
        return False, f"expected source {case['expected_source']!r}, got {result.get('source')!r}"
    if result.get("error"):
        return False, f"unexpected error: {result['error']}"
    rows = result.get("rows") or []
    if not rows:
        return False, "expected at least one row, got none"
    if case.get("expected_answer") is not None:
        return check_expected_answer(rows, case["expected_answer"])
    return check_required_fields(rows, case.get("required_fields", {}))


def run_replay_endpoint(case: dict):
    """GET /api/replay/{match_id}/{round_number}. With no mock_response, hits the real
    database, unmocked -- an unknown match_id must degrade to available:false via
    get_match_replay's never-raise contract, never a 404/500. A case carrying mock_response
    patches get_match_replay() to return it directly, so the endpoint's pass-through of an
    available:true payload (players with shots, engagements) can be pinned without a real
    ingested match on disk."""
    mock_response = case.get("mock_response")
    if mock_response is not None:
        with patch.object(server, "get_match_replay", lambda match_id, round_number: mock_response):
            resp = client.get(f"/api/replay/{case['match_id']}/{case['round_number']}")
    else:
        resp = client.get(f"/api/replay/{case['match_id']}/{case['round_number']}")
    body = resp.json()
    if body != case["expected_response"]:
        return False, f"expected {case['expected_response']}, got {body}"
    return True, ""


def run_setup_defaults(case: dict):
    """GET /api/setup-defaults must answer {replay_dir: str|null} for both detector
    outcomes, and fold a detector crash into null rather than a 500 (never-raise)."""
    with patch.object(server.replay_dir_detect, "detect_replay_dir", lambda: "C:/detected/MatchReplay"):
        found = client.get("/api/setup-defaults").json()
    if found != {"replay_dir": "C:/detected/MatchReplay"}:
        return False, f"detected shape wrong: {found}"
    with patch.object(server.replay_dir_detect, "detect_replay_dir", lambda: None):
        missing = client.get("/api/setup-defaults").json()
    if missing != {"replay_dir": None}:
        return False, f"not-detected shape wrong: {missing}"
    def boom():
        raise RuntimeError("registry exploded")
    with patch.object(server.replay_dir_detect, "detect_replay_dir", boom):
        resp = client.get("/api/setup-defaults")
    if resp.status_code != 200 or resp.json() != {"replay_dir": None}:
        return False, f"detector crash leaked: {resp.status_code} {resp.text[:120]}"
    return True, ""


def run_app_config(case: dict):
    with patch.dict(os.environ, {}, clear=False):
        os.environ.pop("PROXY_URL", None)
        os.environ.pop("PROXY_INVITE_CODE", None)
        dev = client.get("/api/app-config").json()
    if dev["proxy"] is not False or dev["invite_code_set"] is not False or "app_version" not in dev:
        return False, f"dev shape wrong: {dev}"
    with patch.dict(os.environ, {"PROXY_URL": "https://proxy.example", "PROXY_INVITE_CODE": "x"}):
        desktop = client.get("/api/app-config").json()
    if desktop["proxy"] is not True or desktop["invite_code_set"] is not True:
        return False, f"desktop shape wrong: {desktop}"
    return True, ""


def run_invite_code(case: dict):
    with tempfile.TemporaryDirectory() as tmp, \
         patch.dict(os.environ, {"SIEGE_COACH_DATA_DIR": tmp}):
        os.environ.pop("PROXY_URL", None)
        no_proxy = client.post("/api/invite-code", json={"code": "abc"}).json()
        if no_proxy["ok"] is not False or not no_proxy["error"]:
            return False, f"no-proxy build accepted a code: {no_proxy}"
        with patch.dict(os.environ, {"PROXY_URL": "https://proxy.example"}):
            blank = client.post("/api/invite-code", json={"code": "  "}).json()
            if blank["ok"] is not False:
                return False, f"blank code accepted: {blank}"
            def reject(code):
                raise server.proxy_client.ProxyInviteError("Your invite code was not recognized.")
            with patch.object(server.proxy_client, "whoami", reject):
                bad = client.post("/api/invite-code", json={"code": "bad"}).json()
            if bad != {"ok": False, "error": "Your invite code was not recognized."}:
                return False, f"rejection shape wrong: {bad}"
            if server.app_config.get_invite_code() is not None:
                return False, "a rejected code was stored"
            with patch.object(server.proxy_client, "whoami", lambda code: {"label": "friend"}):
                good = client.post("/api/invite-code", json={"code": "good-1"}).json()
            if good != {"ok": True, "label": "friend", "error": None}:
                return False, f"success shape wrong: {good}"
            if server.app_config.get_invite_code() != "good-1":
                return False, "accepted code was not stored"
    os.environ.pop("PROXY_INVITE_CODE", None)  # set by app_config on success; keep cases isolated
    return True, ""


SCENARIOS = {
    "setup_defaults": run_setup_defaults,
    "app_config": run_app_config,
    "invite_code": run_invite_code,
    "setup_validation": run_setup_validation,
    "setup_flow": run_setup_flow,
    "setup_error": run_setup_error,
    "ask": run_ask,
    "replay_endpoint": run_replay_endpoint,
}


def main():
    cases = json.loads(CASES_PATH.read_text(encoding="utf-8"))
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
    out_path.write_text(json.dumps({"score": score, "cases": results}, indent=2, default=json_default),
                        encoding="utf-8")
    print(f"Results saved to {out_path}")


if __name__ == "__main__":
    main()
