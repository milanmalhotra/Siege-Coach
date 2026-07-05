# Eval Expansion (v3.20) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add eval coverage for the v3.17 (playlist filtering), v3.18 (match history), and v3.19 (endpoints + gamertag backfill) surface: live smoke runner extensions + 11 new live cases, plus a new third API eval suite.

**Architecture:** Approach B from the approved spec (`docs/superpowers/specs/2026-07-05-eval-expansion-design.md`): `eval/run_live_smoke.py` gains additive extensions (source-aware checks, `local_db` seeded mode, `default_username`/`expected_row_count` case fields); a brand-new `eval/run_api_eval.py` + `eval/api_cases.json` drives `agent/server.py` in-process via FastAPI TestClient with all external boundaries patched.

**Tech Stack:** Python 3.14 (project venv), pytest, FastAPI TestClient (httpx — already installed), psycopg2, unittest.mock.

## Global Constraints

- **Always run Python via `venv/Scripts/python`** — the system python is a broken 3.8 whose `psycopg2` fails with a DLL error.
- **Zero real API calls and zero real DB writes** in any default eval run. Never pass `--live`. The API runner must never let a real ingestion thread or real `live_client` fetch run.
- Exact server copy (from `agent/server.py`, do not retype from memory): `GAMERTAG_ERROR = "Gamertag not found on Ubisoft servers"`, `FOLDER_ERROR = "Folder not found or contains no .rec files"`.
- Existing scores must not regress: historical eval 49/49, live smoke 22 existing cases all PASS, backend pytest 126 passing, frontend vitest 13 (untouched by this plan).
- All work on branch `eval-expansion`. Commit after every task with `Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>` as the message trailer.
- Run pytest as `venv/Scripts/python -m pytest tests/ -q` from the repo root; run evals as `venv/Scripts/python eval/<runner>.py` from the repo root.
- LLM-routed eval cases (anything calling `answer()`) can flake on classification. If a new case FAILs, first diagnose whether it's a product bug (fix the product — bug policy is fix-in-this-version) or an eval phrasing problem (adjust the question once, document in the final CHANGELOG entry). Do not loop blindly.

## Deviations from the spec (verified during planning)

1. **The playlist zero-row error case is replaced by a `dual-front` extraction case.** The spec guessed a playlist (likely `dual-front`) would be absent from the season fixture; inspection shows every router-normalizable playlist has segments (`ranked` 18, `quick-match` 18, `standard` 8, `event` 8, `arcade` 3, `dual-front` 2), and the normalizer only drops season-less rollups — the zero-row error is unreachable with this fixture. The error path stays covered by `tests/test_agent_season_playlist.py`; the eval slot instead pins the rare `dual-front` playlist extraction end-to-end.
2. **The mode-filter match-history case uses quick-match phrasing, not "ranked".** The local replay DB contains only modes `Bomb` and `QuickMatchBomb`; `MODE_PATTERNS["ranked"] = "%ranked%"` would match nothing, seeding an empty ground truth. `"%quick%"` matches `QuickMatchBomb`.
3. **The named-player-beats-backfill case asks for Xquiset's rank, not K/D.** Normalized `stats` rows have no `kd` field (they carry `kills`/`deaths`), and rank questions have a reliable exact-pin track record in this suite (`rank: 15, rank_points: 2418` uniquely identifies Xquiset's fixture vs. GreasyJam's `22`/`3117`).

## Reference facts (pre-verified, used by tasks below)

- Season fixture normalized rows, newest per playlist (via `normalize_live_rows("season_history", ...)` on `eval/live_fixtures/greasyjam_uplay_season_history.json`):
  - quick-match S42: `{"season": 42, "kd_ratio": 1.16793893129771, "matches_played": 168}` (rank_points is null on quick-match rows — never pin it)
  - ranked S42: `{"season": 42, "kd_ratio": 1.0483870967741935, "rank_points": 3117}`
  - dual-front S38: `{"season": 38, "kd_ratio": 1.3333333333333333}`
- `shape_live_rows()` (agent/agent.py:378) validates every LLM-selected row canonically against the originals and falls back to the full original set on any alteration — pinned exact values (floats included) always appear verbatim; the only LLM risk is *row omission*, so each case pins one highly-identifying row, not a full list.
- Local replay DB: GreasyJam has 12 matches in `replay_match_player_summary`; modes are `Bomb` / `QuickMatchBomb` only.
- `get_match_history()` (agent/replay_ingest.py:464) returns rows verbatim (no LLM shaping) with keys `match_id, played_at, map, mode, blue_score, orange_score, rounds_played, kills, deaths, shots_fired, shots_hit, shot_accuracy_pct`.
- `answer_match_history` errors: multi-player → `"Match history is only supported for one player at a time."`; no rows → `"No ingested match history found for {username}..."`.
- `server.py` internals used by the API runner: `_reset_ingest_state_for_tests()`, module attributes `server.live_stats`, `server.replay_ingest`, endpoint behavior per agent/server.py:96-130.

---

### Task 1: Live smoke checker extensions (`expected_source`, `expected_row_count`, `default_username`)

**Files:**
- Modify: `eval/run_live_smoke.py` (functions `check_case`, `_run_one`)
- Test: `tests/test_run_live_smoke.py` (create)

**Interfaces:**
- Produces: `check_case(case, result)` honoring three new optional case fields — `"expected_source"` (str, overrides the intent-based source inference), `"expected_row_count"` (int, exact row-count gate), `"default_username"` (str, forwarded to `answer()`). Later tasks' JSON cases rely on these exact field names.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_run_live_smoke.py`:

```python
"""Unit tests for eval/run_live_smoke.py's checker logic. The runner lives outside the
agent/ package, so it's loaded by file path rather than plain import."""

import importlib.util
from pathlib import Path
from unittest.mock import patch

_PATH = Path(__file__).parent.parent / "eval" / "run_live_smoke.py"
_SPEC = importlib.util.spec_from_file_location("run_live_smoke", _PATH)
rls = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(rls)


def _result(**overrides):
    base = {"source": "live", "error": None, "rows": [{"kills": 1, "deaths": 2}]}
    base.update(overrides)
    return base


def test_check_case_default_source_inference_unchanged():
    case = {"expected_intent": "live_player", "expect_error": False}
    ok, _ = rls.check_case(case, _result())
    assert ok


def test_check_case_expected_source_overrides_inference():
    case = {"expected_intent": "live_player", "expect_error": False,
            "expected_source": "replay_match_history"}
    ok, detail = rls.check_case(case, _result(source="live"))
    assert not ok and "replay_match_history" in detail
    ok, _ = rls.check_case(case, _result(source="replay_match_history"))
    assert ok


def test_check_case_expected_row_count_enforced():
    case = {"expected_intent": "live_player", "expect_error": False,
            "expected_row_count": 2}
    ok, detail = rls.check_case(case, _result())  # 1 row
    assert not ok and "expected exactly 2 rows" in detail
    two_rows = _result(rows=[{"kills": 1}, {"kills": 2}])
    ok, _ = rls.check_case(case, two_rows)
    assert ok


def test_check_case_row_count_absent_keeps_subset_semantics():
    case = {"expected_intent": "live_player", "expect_error": False,
            "expected_answer": [{"kills": 1}]}
    three_rows = _result(rows=[{"kills": 1}, {"kills": 5}, {"kills": 9}])
    ok, _ = rls.check_case(case, three_rows)
    assert ok  # no count gate when the field is absent


def test_run_one_forwards_default_username():
    captured = {}

    def fake_answer(question, narrate=True, default_username=None):
        captured["default_username"] = default_username
        return _result()

    case = {"id": "x", "question": "What's my K/D?", "expected_intent": "live_player",
            "expect_error": False, "default_username": "GreasyJam"}
    rls._run_one(case, fake_answer)
    assert captured["default_username"] == "GreasyJam"


def test_run_one_passes_none_when_no_default_username():
    captured = {}

    def fake_answer(question, narrate=True, default_username=None):
        captured["default_username"] = default_username
        return _result()

    case = {"id": "x", "question": "q", "expected_intent": "live_player",
            "expect_error": False}
    rls._run_one(case, fake_answer)
    assert captured["default_username"] is None
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `venv/Scripts/python -m pytest tests/test_run_live_smoke.py -v`
Expected: `test_check_case_default_source_inference_unchanged` PASSES (existing behavior); the other five FAIL (`expected_source` ignored, no row-count message, `_run_one` doesn't forward the kwarg).

- [ ] **Step 3: Implement**

In `eval/run_live_smoke.py`, change the first two lines of `check_case` from:

```python
    expected_source = "live" if case["expected_intent"] == "live_player" else "sql"
    actual_source = result.get("source")
```

to:

```python
    expected_source = case.get("expected_source") or (
        "live" if case["expected_intent"] == "live_player" else "sql")
    actual_source = result.get("source")
```

Then, in the same function, immediately after the existing block

```python
    rows = result.get("rows") or []
    if not rows:
        return False, "expected at least one row, got none"
```

insert:

```python
    expected_count = case.get("expected_row_count")
    if expected_count is not None and len(rows) != expected_count:
        return False, f"expected exactly {expected_count} rows, got {len(rows)}"
```

And in `_run_one`, change

```python
    result = answer(case["question"], narrate=False)
```

to:

```python
    result = answer(case["question"], narrate=False,
                    default_username=case.get("default_username"))
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `venv/Scripts/python -m pytest tests/test_run_live_smoke.py -v`
Expected: 6 passed.

- [ ] **Step 5: Verify no regression on the existing suite**

Run: `venv/Scripts/python eval/run_live_smoke.py`
Expected: `Live smoke score: 22/22 (100%)`.

- [ ] **Step 6: Commit**

```bash
git add tests/test_run_live_smoke.py eval/run_live_smoke.py
git commit -m "feat(eval): source-aware checks, row-count gate, default_username passthrough in live smoke runner"
```

---

### Task 2: `local_db` case mode + `--seed` in the live smoke runner

**Files:**
- Modify: `eval/run_live_smoke.py`
- Test: `tests/test_run_live_smoke.py` (extend)

**Interfaces:**
- Consumes: Task 1's checker fields.
- Produces: case mode `"local_db"` (runs unmocked against local Postgres with all five `live_client` fetchers patched to raise `AssertionError`); case field `"seed_sql"` (str); CLI flag `--seed` that fills `expected_answer` (list of row dicts) and `expected_row_count` (int) for every `local_db` case with a `seed_sql`; unseeded `local_db` cases report `skipped` and are excluded from the score.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_run_live_smoke.py`:

```python
def test_local_db_cases_patch_fetchers_to_raise(tmp_path):
    """Inside run_local_db_cases, any live_client fetcher call must raise -- the
    'match history never touches the external API' contract as a hard assertion."""
    import sys
    sys.path.insert(0, str(_PATH.parent.parent / "agent"))
    import live_client

    seen = {}

    def fake_answer(question, narrate=True, default_username=None):
        try:
            live_client.fetch_stats("GreasyJam", "uplay")
            seen["raised"] = False
        except AssertionError:
            seen["raised"] = True
        return {"source": "replay_match_history", "error": None, "rows": [{"kills": 1}]}

    case = {"id": "x", "question": "q", "mode": "local_db",
            "expected_intent": "live_player", "expected_source": "replay_match_history",
            "expect_error": False, "expected_answer": [{"kills": 1}]}
    rls.run_local_db_cases([case], fake_answer)
    assert seen["raised"] is True


def test_local_db_unseeded_case_is_skipped():
    def fake_answer(question, narrate=True, default_username=None):
        raise AssertionError("answer() must not run for an unseeded case")

    case = {"id": "x", "question": "q", "mode": "local_db",
            "expected_intent": "live_player", "expect_error": False,
            "seed_sql": "SELECT 1"}
    results = rls.run_local_db_cases([case], fake_answer)
    assert results[0]["status"] == "skipped"


def test_seed_local_db_cases_writes_expected_answer_and_count(tmp_path, monkeypatch):
    cases = [
        {"id": "a", "mode": "local_db", "seed_sql": "SELECT x", "expect_error": False},
        {"id": "b", "mode": "snapshot", "expected_answer": [{"y": 1}]},
    ]
    cases_path = tmp_path / "cases.json"
    import json
    cases_path.write_text(json.dumps(cases))
    monkeypatch.setattr(rls, "CASES_PATH", cases_path)
    monkeypatch.setattr(rls, "run_sql", lambda sql: [{"map": "Chalet", "kills": 11}])

    rls.seed_local_db_cases()

    reread = json.loads(cases_path.read_text())
    assert reread[0]["expected_answer"] == [{"map": "Chalet", "kills": 11}]
    assert reread[0]["expected_row_count"] == 1
    assert "expected_answer" not in reread[1] or reread[1]["expected_answer"] == [{"y": 1}]
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `venv/Scripts/python -m pytest tests/test_run_live_smoke.py -v`
Expected: the three new tests FAIL with `AttributeError` (`run_local_db_cases` / `seed_local_db_cases` / `run_sql` not defined).

- [ ] **Step 3: Implement**

In `eval/run_live_smoke.py`:

Add to the imports block (`os` and DB access mirror `eval/run_eval.py`):

```python
import os
from contextlib import ExitStack

import psycopg2
import psycopg2.extras
from dotenv import load_dotenv

load_dotenv()
```

After the `FIXTURES_DIR` constant, add:

```python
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
```

After `run_snapshot_cases`, add:

```python
def _raise_no_api(*args, **kwargs):
    raise AssertionError(
        "local_db case attempted a live API call -- these cases must be 100% local Postgres")


def run_local_db_cases(cases: List[dict], answer) -> List[dict]:
    """Runs cases against the real local replay tables. No fixtures are involved, but every
    live_client fetcher is patched to raise, turning 'match history never touches the external
    API' from a docstring into a hard eval assertion. Cases whose ground truth hasn't been
    seeded yet (seed_sql present, expected_answer absent) are reported as skipped, mirroring
    run_eval.py's SKIP semantics."""
    sys.path.insert(0, str(ROOT / "agent"))
    import live_client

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
```

In `run_live_smoke()`, extend the partition and scoring. Replace:

```python
    no_api_cases = [c for c in all_cases if c.get("mode") is None]
    snapshot_cases = [c for c in all_cases if c.get("mode") == "snapshot"]
    canary_cases = [c for c in all_cases if c.get("mode") == "canary"]

    results = []
    results.extend(_run_one(c, answer) for c in no_api_cases)
    results.extend(run_snapshot_cases(snapshot_cases, answer))
```

with:

```python
    no_api_cases = [c for c in all_cases if c.get("mode") is None]
    snapshot_cases = [c for c in all_cases if c.get("mode") == "snapshot"]
    local_db_cases = [c for c in all_cases if c.get("mode") == "local_db"]
    canary_cases = [c for c in all_cases if c.get("mode") == "canary"]

    results = []
    results.extend(_run_one(c, answer) for c in no_api_cases)
    results.extend(run_snapshot_cases(snapshot_cases, answer))
    results.extend(run_local_db_cases(local_db_cases, answer))
```

and replace the scoring lines:

```python
    passed = sum(1 for r in results if r["status"] == "PASS")
    total = len(results)
```

with:

```python
    scored = [r for r in results if r["status"] != "skipped"]
    passed = sum(1 for r in scored if r["status"] == "PASS")
    total = len(scored)
```

In `main()`, add the flag and dispatch:

```python
    parser.add_argument("--seed", action="store_true",
                        help="Populate expected_answer for local_db cases from their seed_sql")
    args = parser.parse_args()
    if args.seed:
        print("Seeding local_db expected answers from database...")
        seed_local_db_cases()
        return
    run_live_smoke(include_canary=args.live)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `venv/Scripts/python -m pytest tests/test_run_live_smoke.py -v`
Expected: 9 passed.

- [ ] **Step 5: Verify no regression**

Run: `venv/Scripts/python eval/run_live_smoke.py`
Expected: `Live smoke score: 22/22 (100%)` (no local_db cases exist yet).

- [ ] **Step 6: Commit**

```bash
git add tests/test_run_live_smoke.py eval/run_live_smoke.py
git commit -m "feat(eval): local_db case mode with no-API assertion and --seed ground-truth seeding"
```

---

### Task 3: v3.17 playlist-filtering cases (3 snapshot cases)

**Files:**
- Modify: `eval/live_cases.json` (append 3 cases at the end of the array)

**Interfaces:**
- Consumes: nothing new — pure snapshot cases using the existing fixture machinery.

- [ ] **Step 1: Append the three cases**

Append to the end of the JSON array in `eval/live_cases.json` (after `live_season_improving_named`):

```json
{
  "id": "live_season_playlist_quickmatch",
  "question": "How has GreasyJam done in casual over the past few seasons?",
  "mode": "snapshot",
  "expected_intent": "live_player",
  "expect_error": false,
  "expected_answer": [{"season": 42, "kd_ratio": 1.16793893129771, "matches_played": 168}],
  "notes": "v3.17 playlist filtering: 'casual' must normalize to quick-match and filter to those rows. The pinned row is the fixture's newest quick-match segment; its kd_ratio/matches_played values exist in NO ranked row, so a broken filter (ranked default leaking through) fails this case. rank_points is deliberately not pinned -- quick-match rows carry null there."
},
{
  "id": "live_season_playlist_ranked_default",
  "question": "How has GreasyJam's rank changed over the past few seasons?",
  "mode": "snapshot",
  "expected_intent": "live_player",
  "expect_error": false,
  "expected_answer": [{"season": 42, "kd_ratio": 1.0483870967741935, "rank_points": 3117}],
  "notes": "v3.17 ranked default: no playlist named, so DEFAULT_SEASON_PLAYLIST must apply. Same question as the structural live_season_history_greasyjam case, but pinning the newest ranked segment's exact values -- the structural case never checked WHICH playlist came back."
},
{
  "id": "live_season_playlist_dualfront",
  "question": "How did GreasyJam do in dual front?",
  "mode": "snapshot",
  "expected_intent": "live_player",
  "expect_error": false,
  "expected_answer": [{"season": 38, "kd_ratio": 1.3333333333333333}],
  "notes": "v3.17 rare-playlist extraction: 'dual front' must normalize to dual-front. Replaces the spec's zero-row error case -- planning verified every normalizable playlist has fixture segments, so the honest-error path is unreachable here (it stays covered by tests/test_agent_season_playlist.py). The fixture has exactly 2 dual-front segments; S38's kd_ratio appears in no other playlist's rows."
}
```

- [ ] **Step 2: Run the suite**

Run: `venv/Scripts/python eval/run_live_smoke.py`
Expected: `Live smoke score: 25/25 (100%)`.

If a new case FAILs: read the printed detail. A wrong-playlist row set is a product bug (fix per bug policy, with its own test); a router misclassification of the question phrasing is an eval-tuning issue (adjust the phrasing once and note it for the CHANGELOG).

- [ ] **Step 3: Commit**

```bash
git add eval/live_cases.json
git commit -m "test(eval): pin v3.17 season playlist filtering (quick-match, ranked default, dual-front)"
```

---

### Task 4: v3.18 match-history cases (5 cases, `local_db` mode)

**Files:**
- Modify: `eval/live_cases.json` (append 5 cases)

**Interfaces:**
- Consumes: Task 2's `local_db` mode, `seed_sql`, `--seed`; Task 1's `expected_source`.

- [ ] **Step 1: Append the five cases**

Append to the JSON array in `eval/live_cases.json`:

```json
{
  "id": "live_match_history_last3",
  "question": "How did GreasyJam do in their last 3 matches?",
  "mode": "local_db",
  "expected_intent": "live_player",
  "expected_source": "replay_match_history",
  "expect_error": false,
  "seed_sql": "SELECT map, kills, deaths FROM replay_match_player_summary WHERE LOWER(username) = LOWER('GreasyJam') ORDER BY played_at DESC LIMIT 3",
  "notes": "v3.18: 'last N matches' must route to local replay data (source assertion), return exactly 3 rows (--seed writes expected_row_count), and match the view's ground truth. Rows come straight from get_match_history() with no LLM shaping, so exact matching is safe."
},
{
  "id": "live_match_history_quickmatch_filter",
  "question": "How did GreasyJam's quick match games go?",
  "mode": "local_db",
  "expected_intent": "live_player",
  "expected_source": "replay_match_history",
  "expect_error": false,
  "seed_sql": "SELECT map, kills, deaths FROM replay_match_player_summary WHERE LOWER(username) = LOWER('GreasyJam') AND mode ILIKE '%quick%' ORDER BY played_at DESC",
  "notes": "v3.18 mode filter. Uses quick-match (matches the DB's 'QuickMatchBomb' mode label via MODE_PATTERNS['quick-match'] = '%quick%') instead of the spec's 'ranked' example -- the local DB has no ranked-mode replays, which would seed empty ground truth. If the router extracts a spurious match_count from this phrasing, the row-count check fails; adjust phrasing once if needed and note it."
},
{
  "id": "live_match_history_all",
  "question": "Show me all of GreasyJam's ingested matches.",
  "mode": "local_db",
  "expected_intent": "live_player",
  "expected_source": "replay_match_history",
  "expect_error": false,
  "seed_sql": "SELECT map, kills, deaths FROM replay_match_player_summary WHERE LOWER(username) = LOWER('GreasyJam') ORDER BY played_at DESC",
  "notes": "v3.18: no N named -> all ingested matches for the player (12 at seeding time; --seed keeps the count current)."
},
{
  "id": "live_match_history_two_players_error",
  "question": "Compare GreasyJam's and Xquiset's last 3 matches.",
  "mode": "local_db",
  "expected_intent": "live_player",
  "expected_source": "replay_match_history",
  "expect_error": true,
  "error_contains": "one player at a time",
  "notes": "v3.18 single-player guard: answer_match_history refuses multi-player questions rather than guessing. No seed_sql -- error cases have no ground-truth rows."
},
{
  "id": "live_match_history_vs_season_routing",
  "question": "Is GreasyJam improving this season?",
  "mode": "snapshot",
  "expected_intent": "live_player",
  "expect_error": false,
  "required_fields": {"season": "number", "rank_points": "number"},
  "notes": "v3.18 routing discrimination: a season-trend phrasing must stay on season_history (source 'live', season-shaped rows), not misfire into match_history -- the exact boundary the v3.18 classification prompt draws. Snapshot mode: a misroute to match_history would also fail loudly because no fixtures are mocked for it."
}
```

- [ ] **Step 2: Seed ground truth**

Run: `venv/Scripts/python eval/run_live_smoke.py --seed`
Expected output: three `[live_match_history_*] -> N row(s)` lines (3, then the quick-match count, then 12) and `Seeded 3 local_db case(s)`. Inspect `eval/live_cases.json` afterwards: the three seeded cases must now have `expected_answer` arrays and `expected_row_count` ints; the error case and the routing case must be untouched.

- [ ] **Step 3: Run the suite**

Run: `venv/Scripts/python eval/run_live_smoke.py`
Expected: `Live smoke score: 30/30 (100%)`.

Diagnosis guide for FAILs: `expected source 'replay_match_history', got 'live'` → router misroute (product bug or phrasing); `expected exactly N rows` on the quick-match case → router extracted a spurious match_count (phrasing); AssertionError about a live API call → the match-history path touched live_client (serious product bug — v3.18's core contract).

- [ ] **Step 4: Commit**

```bash
git add eval/live_cases.json
git commit -m "test(eval): seeded local_db match-history cases (routing, filters, guards) for v3.18"
```

---

### Task 5: v3.19 gamertag-backfill cases (3 cases)

**Files:**
- Modify: `eval/live_cases.json` (append 3 cases)

**Interfaces:**
- Consumes: Task 1's `default_username` passthrough; Task 2's `local_db` mode.

- [ ] **Step 1: Append the three cases**

```json
{
  "id": "live_my_kd_with_default_username",
  "question": "What's my K/D?",
  "mode": "snapshot",
  "default_username": "GreasyJam",
  "expected_intent": "live_player",
  "expect_error": false,
  "required_fields": {"kills": "number", "deaths": "number"},
  "notes": "v3.19 backfill: the exact question that live_my_kd_no_identity expects to ERROR without an identity must SUCCEED when the chat UI's signed-in gamertag backfills the router's empty usernames. That error case stays untouched -- the pair documents the contract from both sides."
},
{
  "id": "live_my_last_match_backfill",
  "question": "How did I do in my last match?",
  "mode": "local_db",
  "default_username": "GreasyJam",
  "expected_intent": "live_player",
  "expected_source": "replay_match_history",
  "expect_error": false,
  "seed_sql": "SELECT map, kills, deaths FROM replay_match_player_summary WHERE LOWER(username) = LOWER('GreasyJam') ORDER BY played_at DESC LIMIT 1",
  "notes": "v3.19's hand-verified end-to-end flow ('How did I do in my last match?' + signed-in gamertag -> replay_match_history), now scored: backfill and match-history routing composed."
},
{
  "id": "live_named_player_beats_backfill",
  "question": "What rank is Xquiset?",
  "mode": "snapshot",
  "default_username": "GreasyJam",
  "expected_intent": "live_player",
  "expect_error": false,
  "expected_answer": [{"rank": 15, "rank_points": 2418}],
  "notes": "v3.19 guard: a named player must never be overridden by the signed-in gamertag. rank 15 / 2418 RP is Xquiset's fixture; GreasyJam's is rank 22 / 3117 -- answering for the wrong player fails on exact values. (Rank phrasing, not K/D: normalized stats rows carry kills/deaths, not a kd field, and rank pins have a reliable track record in this suite.)"
}
```

- [ ] **Step 2: Seed the new local_db case**

Run: `venv/Scripts/python eval/run_live_smoke.py --seed`
Expected: `live_my_last_match_backfill -> 1 row(s)` among the output; the previously seeded cases re-seed to identical values.

- [ ] **Step 3: Run the suite**

Run: `venv/Scripts/python eval/run_live_smoke.py`
Expected: `Live smoke score: 33/33 (100%)`.

- [ ] **Step 4: Run the full pytest suite (checkpoint before the API work)**

Run: `venv/Scripts/python -m pytest tests/ -q`
Expected: 135 passed (126 existing + 9 from Tasks 1-2).

- [ ] **Step 5: Commit**

```bash
git add eval/live_cases.json
git commit -m "test(eval): gamertag backfill cases (fills blank, composes with match history, never overrides named player)"
```

---

### Task 6: API eval runner + `/api/setup` validation cases

**Files:**
- Create: `eval/run_api_eval.py`
- Create: `eval/api_cases.json`

**Interfaces:**
- Consumes: `run_live_smoke.check_expected_answer`, `run_live_smoke.check_required_fields`, `run_live_smoke._load_fixture` (same-directory import — when run as a script, `eval/` is `sys.path[0]`); `server._reset_ingest_state_for_tests()`.
- Produces: `eval/run_api_eval.py` with a `SCENARIOS` dict mapping `case["scenario"]` → handler returning `(ok: bool, detail: str)`. Tasks 7-8 add handlers `run_setup_flow`, `run_setup_error`, `run_ask` to this dict and cases to the JSON.

- [ ] **Step 1: Create `eval/run_api_eval.py`**

```python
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
```

- [ ] **Step 2: Create `eval/api_cases.json` with the three validation cases**

```json
[
  {
    "id": "api_setup_bad_gamertag",
    "scenario": "setup_validation",
    "gamertag": "nosuchplayer12345", "gamertag_valid": false,
    "replay_dir": "C:/fake/replays", "folder_valid": true,
    "expected_response": {"ok": false, "errors": {"gamertag": "Gamertag not found on Ubisoft servers", "replay_dir": null}},
    "notes": "Field-level error with the mockups' exact copy; the valid folder must NOT be flagged."
  },
  {
    "id": "api_setup_bad_folder",
    "scenario": "setup_validation",
    "gamertag": "GreasyJam", "gamertag_valid": true,
    "replay_dir": "C:/does/not/exist", "folder_valid": false,
    "expected_response": {"ok": false, "errors": {"gamertag": null, "replay_dir": "Folder not found or contains no .rec files"}},
    "notes": "Folder error alone; the valid gamertag must NOT be flagged."
  },
  {
    "id": "api_setup_both_bad",
    "scenario": "setup_validation",
    "gamertag": "nosuchplayer12345", "gamertag_valid": false,
    "replay_dir": "C:/does/not/exist", "folder_valid": false,
    "expected_response": {"ok": false, "errors": {"gamertag": "Gamertag not found on Ubisoft servers", "replay_dir": "Folder not found or contains no .rec files"}},
    "notes": "Both errors reported together in one response -- the UI shows them independently."
  }
]
```

- [ ] **Step 3: Run the new suite**

Run: `venv/Scripts/python eval/run_api_eval.py`
Expected: `API eval score: 3/3 (100%)`.

- [ ] **Step 4: Commit**

```bash
git add eval/run_api_eval.py eval/api_cases.json
git commit -m "feat(eval): third eval suite -- API runner with /api/setup validation cases"
```

---

### Task 7: Ingestion flow + double-start + error-state cases

**Files:**
- Modify: `eval/run_api_eval.py` (add two handlers, register in `SCENARIOS`)
- Modify: `eval/api_cases.json` (append 2 cases)

**Interfaces:**
- Consumes: Task 6's runner skeleton, `_wait_for_state`, `GOOD_STATS`.
- Produces: `run_setup_flow(case)` and `run_setup_error(case)` handlers.

- [ ] **Step 1: Add the handlers**

Insert after `run_setup_validation` in `eval/run_api_eval.py`:

```python
def run_setup_flow(case: dict):
    """Happy path + double-start guard in one flow: the fake ingestion blocks on an Event
    so the 'running' window is deterministic, a second setup call lands inside it, then the
    fake finishes and the final status must carry its exact counters."""
    release = threading.Event()
    sync_calls = []

    def fake_sync(replay_dir, cb):
        sync_calls.append(replay_dir)
        cb({"matches_done": 0, "matches_total": 2, "rounds_ingested": 0})
        release.wait(timeout=5)
        cb({"matches_done": 2, "matches_total": 2, "rounds_ingested": 18})

    payload = {"gamertag": "GreasyJam", "replay_dir": "C:/fake/replays"}
    with patch.object(server.live_stats, "get_live_stats", lambda u, p, s: dict(GOOD_STATS)), \
         patch.object(server.replay_ingest, "scan_match_folders", lambda path: ["fake"]), \
         patch.object(server.replay_ingest, "sync_replays_with_progress", fake_sync):
        first = client.post("/api/setup", json=payload).json()
        if not first["ok"]:
            return False, f"happy-path setup failed validation: {first}"
        running = client.get("/api/ingest-status").json()
        if running["state"] != "running":
            return False, f"expected state 'running' right after setup, got {running}"
        second = client.post("/api/setup", json=payload).json()
        release.set()
        done = _wait_for_state("done")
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
```

Register both in `SCENARIOS`:

```python
SCENARIOS = {
    "setup_validation": run_setup_validation,
    "setup_flow": run_setup_flow,
    "setup_error": run_setup_error,
}
```

- [ ] **Step 2: Append the two cases to `eval/api_cases.json`**

```json
{
  "id": "api_setup_happy_and_double_start",
  "scenario": "setup_flow",
  "expected_final_status": {"state": "done", "matches_done": 2, "matches_total": 2, "rounds_ingested": 18},
  "notes": "Happy path: running -> done with the fake's exact counters, and a second setup call inside the running window must not start a second ingestion (lock guard)."
},
{
  "id": "api_ingest_error_state",
  "scenario": "setup_error",
  "notes": "A dying ingestion thread must surface state 'error' via /api/ingest-status -- the genuinely-reachable error state from v3.19's fix cycle, now scored."
}
```

- [ ] **Step 3: Run the suite**

Run: `venv/Scripts/python eval/run_api_eval.py`
Expected: `API eval score: 5/5 (100%)`.

- [ ] **Step 4: Commit**

```bash
git add eval/run_api_eval.py eval/api_cases.json
git commit -m "test(eval): ingestion flow, double-start guard, and reachable error state through the API"
```

---

### Task 8: `/api/ask` cases (real LLM through the HTTP layer)

**Files:**
- Modify: `eval/run_api_eval.py` (add `run_ask` handler, register it)
- Modify: `eval/api_cases.json` (append 2 cases)

**Interfaces:**
- Consumes: `run_live_smoke.check_expected_answer` / `check_required_fields` / `_load_fixture` (imported in Task 6); `live_client` / `live_stats` module handles (imported in Task 6).

- [ ] **Step 1: Add the handler**

Insert after `run_setup_error`:

```python
def run_ask(case: dict):
    """POST /api/ask with the chat UI's signed-in gamertag. live_client is patched to the
    frozen fixtures and the cache check is bypassed (exactly like run_live_smoke.py's
    snapshot mode), but the router/backfill/shaping LLM steps all run for real -- through
    the actual HTTP request path, resolve_followup included (empty history -> zero-LLM skip)."""
    with patch.object(live_client, "fetch_stats",
                      lambda u, p, platform_family="pc": _load_fixture(u, "stats")), \
         patch.object(live_client, "fetch_operator_stats",
                      lambda u, p: _load_fixture(u, "operator_stats")), \
         patch.object(live_client, "fetch_account_info",
                      lambda u, p: _load_fixture(u, "account_info")), \
         patch.object(live_client, "fetch_is_banned",
                      lambda u, p: _load_fixture(u, "ban_status")), \
         patch.object(live_client, "fetch_seasons_stats",
                      lambda u, p: _load_fixture(u, "season_history")), \
         patch.object(live_stats, "_get_cached",
                      lambda username, platform, stat_type: None):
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
```

Register it: add `"ask": run_ask,` to `SCENARIOS`.

- [ ] **Step 2: Append the two cases**

```json
{
  "id": "api_ask_gamertag_backfill",
  "scenario": "ask",
  "question": "What's my K/D?",
  "gamertag": "GreasyJam",
  "expected_source": "live",
  "required_fields": {"kills": "number", "deaths": "number"},
  "notes": "The v3.19 backfill through the real HTTP layer: AskRequest.gamertag -> answer(default_username=...) -> live stats rows. The live smoke suite pins this at the answer() level; this case proves the HTTP wiring."
},
{
  "id": "api_ask_named_player_wins_http",
  "scenario": "ask",
  "question": "What rank is Xquiset?",
  "gamertag": "GreasyJam",
  "expected_source": "live",
  "expected_answer": [{"rank": 15, "rank_points": 2418}],
  "notes": "Named player must beat the signed-in gamertag through the endpoint too -- exact values are Xquiset's fixture (GreasyJam's would be 22/3117)."
}
```

- [ ] **Step 3: Run the suite**

Run: `venv/Scripts/python eval/run_api_eval.py`
Expected: `API eval score: 7/7 (100%)`. (Each ask case makes real LLM calls — classification + row shaping + narration — but zero r6data calls.)

- [ ] **Step 4: Commit**

```bash
git add eval/run_api_eval.py eval/api_cases.json
git commit -m "test(eval): /api/ask gamertag backfill and named-player precedence through the HTTP layer"
```

---

### Task 9: Housekeeping — eval skill doc, full verification, CHANGELOG v3.20

**Files:**
- Modify: `.claude/skills/eval/SKILL.md`
- Modify: `CHANGELOG.md` (new v3.20 section at top)

- [ ] **Step 1: Update the eval skill doc**

In `.claude/skills/eval/SKILL.md`, add a third row to the suite table:

```markdown
| API eval | `source venv/Scripts/activate && python eval/run_api_eval.py` | FastAPI endpoints (`agent/server.py`) in `eval/api_cases.json` -- TestClient in-process, all external boundaries mocked |
```

Add to the "When to run which" list:

```markdown
- Changed `agent/server.py` or `eval/api_cases.json` → run the API eval.
- `--seed` on `run_live_smoke.py` re-seeds `local_db` (match-history) cases from the local replay tables — re-run it after ingesting new replays, then re-run the suite.
```

- [ ] **Step 2: Full verification run**

Run all four commands from the repo root; record each output line verbatim:

```
venv/Scripts/python -m pytest tests/ -q            # expect: 135 passed
venv/Scripts/python eval/run_eval.py               # expect: Score: 49/49 (100%)
venv/Scripts/python eval/run_live_smoke.py         # expect: Live smoke score: 33/33 (100%)
venv/Scripts/python eval/run_api_eval.py           # expect: API eval score: 7/7 (100%)
```

- [ ] **Step 3: Write the CHANGELOG v3.20 entry**

Add at the top of `CHANGELOG.md`, following the established section format (What changed / Why / Status), reporting all three eval scores plus the pytest count, the 22→33 live-case growth, the new third suite, the three spec deviations from this plan's "Deviations" section, and any case phrasings adjusted or product bugs fixed during Tasks 3-8.

- [ ] **Step 4: Commit**

```bash
git add .claude/skills/eval/SKILL.md CHANGELOG.md
git commit -m "docs: v3.20 changelog and eval skill guidance for the three-suite setup"
```
