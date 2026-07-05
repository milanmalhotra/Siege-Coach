# Eval Expansion (v3.20) — Design

**Date:** 2026-07-05
**Status:** Approved design, pending implementation plan
**Branch:** `eval-expansion`

## Problem

Three consecutive versions shipped new user-facing surface with zero new eval cases, each
flagging the gap as a follow-up in its CHANGELOG entry:

- **v3.17** — `season_history` playlist filtering (playlist extraction in the router, ranked
  default, honest zero-row error).
- **v3.18** — `match_history` routing (a new `stat_type`, `match_count`/`mode` classification
  fields, and a 100%-local Postgres answer path via `replay_match_player_summary`).
- **v3.19** — `/api/setup`, `/api/ingest-status`, and the `default_username` gamertag backfill
  on `answer()`.

The next planned work (answer format/language + viz improvements) will change exactly this
surface, so it must be measurable first. This version adds no product behavior — only
measurement — except where a new case exposes a real bug (see Bug policy).

## Scope decisions (made during brainstorming)

1. **The HTTP endpoints are in scope**, covered by a new third eval suite, not just pytest.
2. **Match-history cases use seeded exact values** (like `run_eval.py --seed`), not
   structural checks and not a mocked query layer.
3. **Bug policy: fix in this version.** If new cases expose real bugs in v3.17/18/19
   behavior, the version is not done until all suites are back at 100%.
4. **Suite structure: Approach B.** The live smoke suite gets modest extensions for
   answer()-path cases; a separate new suite covers the API layer. Three score lines in
   CHANGELOG from v3.20 on.

## Part 1 — Live smoke runner extensions (`eval/run_live_smoke.py`)

All additive; the existing 22 cases and their checking semantics are untouched.

1. **Source-aware checking.** Cases gain an optional `"expected_source"` field. Default
   remains the current inference (`"live"` for `live_player` intent, `"sql"` otherwise), so
   existing cases are unaffected. Match-history cases set
   `"expected_source": "replay_match_history"` — this is the routing assertion that would
   catch a v3.18-style misroute.
2. **New case mode `"local_db"`.** Runs against the real local replay tables with **no
   fixture patching**, but all `live_client` fetchers are patched to raise for the duration
   of the case — v3.18's "match history never touches the external API" contract becomes a
   hard eval assertion.
3. **`--seed` flag**, mirroring `run_eval.py`'s design. Each `local_db` case carries a
   hand-written `seed_sql` (independent ground truth against `replay_match_player_summary`);
   `--seed` executes it and writes the result into the case's `expected_answer`. Seeding
   never derives ground truth from `get_match_history()` itself (circular). Re-run `--seed`
   after ingesting new replays.
4. **Two new optional case fields:**
   - `"default_username"` — passed through as `answer(question, default_username=...)`.
   - `"expected_row_count"` — exact row-count check for deterministic answers ("last 3
     matches" must return exactly 3 rows); the existing subset-match checker deliberately
     doesn't enforce counts for LLM-shaped rows, and continues not to when this field is
     absent.

## Part 2 — New live smoke cases (`eval/live_cases.json`, 22 → ~33)

### v3.17 — playlist filtering (snapshot mode, existing `greasyjam_uplay_season_history.json` fixture)

| Case | Question shape | Check |
|---|---|---|
| casual playlist named | "How has GreasyJam done in casual over the seasons?" | expected rows pin `playlist: "quick-match"` values from the fixture |
| ranked default | no playlist named | expected rows pin `playlist: "ranked"` (existing structural case never checks which playlist came back) |
| honest zero-row error | a playlist the fixture has no rows for | `expect_error` + `error_contains: "No ... season data"`. Which playlist is absent (likely `dual-front`) is verified against the fixture during planning |

### v3.18 — match history (`local_db` mode, seeded)

| Case | Question shape | Check |
|---|---|---|
| last N | "GreasyJam's last 3 matches" | `expected_row_count: 3` + seeded map/kills/deaths |
| mode filter | "recent ranked matches" | mode-filtered `seed_sql` |
| all matches | no N named | seeded full list |
| multi-player guard | two usernames | `expect_error: "one player at a time"` |
| routing discrimination | season-trend phrasing ("is GreasyJam improving this season?") | must route `source: "live"` (season_history), not match history |

### v3.19 — gamertag backfill

| Case | Question shape | Check |
|---|---|---|
| backfill fills blank | "What's my K/D?" + `default_username: GreasyJam` | succeeds via snapshot fixtures (mirror of the kept no-identity error case) |
| backfill through match history | "How did I do in my last match?" + `default_username` | `local_db`, `expected_row_count: 1`, seeded — v3.19's hand-verified flow, now scored |
| named player wins | "What's Xquiset's K/D?" + `default_username: GreasyJam` | answers for **Xquiset** (backfill must never override a named player; Xquiset fixtures exist) |

## Part 3 — New API suite (`eval/api_cases.json` + `eval/run_api_eval.py`)

**Harness.** FastAPI TestClient (via `httpx`, already a dependency) drives `agent/server.py`'s
app in-process — no uvicorn, no port. Two standing rules:

- **The r6data boundary is always patched** — `/api/setup`'s gamertag validation gets a
  fixture-backed `get_live_stats`; no quota is ever spent.
- **Ingestion never runs for real** — `sync_replays_with_progress` is patched with a
  controllable fake; folder validation uses a temp directory. No thread ever writes to the
  real DB (the v3.19 test-isolation flake, encoded as a harness rule).

**Cases (~7):**

- `/api/setup`: bad gamertag → field-level error with the mockups' exact copy; bad folder
  path → field error; both bad → both errors; happy path → ingestion started; second call
  while running → lock guard, no double-start.
- `/api/ingest-status`: running → done progression; the reachable error state (a dying
  ingestion thread must surface `state: "error"`, never poll "running" forever).
- `/api/ask` with `gamertag`: the backfill through the real HTTP layer, `live_client`
  fixture-patched, **real LLM router in the loop** — what distinguishes these from pytest
  (which mocks `answer()` entirely).

**Conventions:** same as the other runners — `PASS`/`FAIL: reason` per case, a final score
line, timestamped results JSON in `eval/results/`. Run from the venv
(`venv/Scripts/python eval/run_api_eval.py`).

## Testing

New runner logic gets pytest coverage alongside the eval runs themselves: the
`expected_source` / `expected_row_count` / `default_username` checker paths, the `local_db`
fetcher-raise patching, the `seed_sql` seeding mechanism, and the API harness's mocking rules
(in particular: no real thread spawn, no real fetcher call). Existing tests must stay green
(126 backend + 13 vitest at v3.19).

## Housekeeping

- `.claude/skills/eval/SKILL.md` gains the third suite's row and run guidance.
- CHANGELOG v3.20 reports three score lines; all future versions report three.
- README untouched (still Phase 4 scope).
- Work on branch `eval-expansion`, subagent-driven development, final whole-branch review
  before merge (standard workflow).

## Success criteria

- Historical eval still 49/49; live smoke at ~33/~33 (100%) including the new cases; new API
  suite at ~7/~7 (100%).
- Zero real API calls and zero real DB writes across all default (non-`--live`) eval runs.
- Any bug surfaced by a new case is fixed on this branch before merge, and documented in the
  CHANGELOG entry.

## Explicitly out of scope

- Any answer format/language/viz changes (next version, measured against this baseline).
- `hybrid-replay-ingestion` (separate approved spec).
- Eval cases for narration prose quality (no scoring mechanism designed for prose; the
  format/language brainstorm may produce one).
- The SQL eval (`eval/cases.json`) — v3.17/18/19 shipped no historical-path changes.
