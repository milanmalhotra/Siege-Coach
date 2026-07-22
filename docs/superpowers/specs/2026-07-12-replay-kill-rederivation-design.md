# Replay Kill Re-Derivation (Issue #58) — Design Spec

**Date:** 2026-07-12
**Status:** Shipped in v3.30 (brainstormed 2026-07-12; sequenced ahead of #60 by explicit decision)
**Related issues:** #58 (this fix), #60 (scoreboard + killfeed, deliberately paused until this
ships), #55 (stale positions — unaffected, still blocked upstream), #23 (is_trade, unchanged)

## Problem

`replay_operator_round_stats` and `replay_engagements` undercount kills badly. Diagnosed
2026-07-12 against the real fixture (`tests/fixtures/_replay_response.json`, 3 rounds):

- The current derivation counts kills/deaths **only from `analysis.hits` rows with `isKill`**.
  In the fixture, that finds **10 of 22 kills**.
- `analysis.hits` and `analysis.shots` are **incomplete telemetry** in stored
  parser-v1.0.0 responses: most missing kills have *no hits rows at all* near the death, and
  several players who got kills have *zero* rows in `analysis.shots` (the "1 kill, 0 shots
  fired" contradiction from #58).
- `analysis.gameEvents` (type `"kill"`, with `timeSecs`, `text`, `headshot`) and
  `analysis.deathTimings` (structured `username` per death) are **complete and mutually
  corroborating**: kill counts equal death counts in every fixture round (5/5, 9/9, 8/8).
  Where hits-kills exist they agree 1:1 with gameEvents (one apparent mismatch was
  shot-time-vs-event-time skew on the same kill, not a disagreement).

So this is **our derivation bug**, not upstream parser drift: the complete kill record was in
`raw_response` all along. It is fixable locally, with no replay re-uploads and no quota spend.

## Approach (chosen over alternatives)

**Fix the pure derivation functions + one-time backfill over stored `raw_response`s** — the
same two-part pattern as the 2026-07-06 engagement-outcome fix. Rejected alternatives:
answer-time parsing (every stored-table consumer would need rewiring; wrong layer) and
union-merging hits with gameEvents (fuzzy time-window matching for zero extra correctness,
since gameEvents is a strict superset).

## Derivation changes (`siege_coach_backend/data/replay_ingest.py`)

### `derive_operator_round_stats()`

- **Kills** count from `gameEvents` entries with `type == "kill"`: split `text` on
  `" killed "`, then validate both sides against the round's known usernames
  (`analysis.players`). An event that doesn't parse to two known usernames is logged and
  skipped — never raise, never guess. (Username-containing-"killed" pathology is handled by
  validation, not cleverness.)
- **Deaths** count from `deathTimings` (structured `username`, no text parsing). Also counts
  killer-less deaths (bleed-outs/suicides), which have no kill event.
- **Shots/accuracy stay hits-based** (best available data), with a **telemetry guard**: if a
  player has ≥1 gameEvents kill AND zero rows in `analysis.shots`, that player-round's
  telemetry is provably missing → `shots_fired`, `shots_hit`, `shot_accuracy_pct`,
  `headshots`, `headshot_pct` are all `NULL` for that row. NULL = "unknown" is this schema's
  existing convention; 0 keeps meaning "genuinely fired nothing".
- `is_clutch` unchanged — `derive_clutches()` already reads `deathTimings`, which is complete.

### `derive_engagements()`

- Engagement rows enumerate from **gameEvents kills** (same parse+validate as above), so every
  real kill gets a row. `player_a`, `player_b`, `winner` always set.
- The first-shooter/outcome heuristic still compares shot timestamps, but the lookback window
  anchors on the gameEvent's `timeSecs` (previously the killing hit's `shotTimeSecs`; the
  heuristic is documented as approximate, and event time ≈ hit time).
- **Honesty guard:** if the shooter's round telemetry is flagged missing (kill but zero shots
  rows), `first_shooter` and `outcome` are `NULL` instead of a false
  `"shooter_won_no_return_fire"`. The three existing `outcome` values keep their exact
  semantics from the engagement-outcome fix — no relabeling.
- **New `headshot` boolean per engagement**, read from the gameEvents kill's `headshot` flag.
  Structured truth that #60's killfeed will consume later.

## Schema (`db/schema.sql`, re-runnable idiom)

- `ALTER TABLE replay_matches ADD COLUMN IF NOT EXISTS parser_version TEXT;` — stamped from
  `rounds[0].parserVersion` (each round carries `parserVersion` top-level, e.g.
  `"r6-parser-1.0.0"`; log a warning if rounds within one match ever disagree). Makes future
  upstream parser drift diagnosable.
- `ALTER TABLE replay_operator_round_stats ALTER COLUMN shots_fired DROP NOT NULL;` — likewise
  `shots_hit` and `headshots` (idempotent), so the telemetry guard can write NULL. Schema
  comment states the NULL-vs-0 distinction.
- `ALTER TABLE replay_engagements ADD COLUMN IF NOT EXISTS headshot BOOLEAN;` — nullable;
  stays NULL for legacy rows that never get re-derived.

## Backfill (one-time, safely re-runnable)

- New `rederive_stored_matches()` in `replay_ingest.py`: for each `replay_matches` row with
  `raw_response IS NOT NULL`, in **one transaction per match**: delete that match's
  `replay_operator_round_stats` + `replay_engagements` rows, re-derive from the stored JSON,
  insert fresh rows, stamp `parser_version`. Per-match errors log and continue.
- Thin entrypoint `scripts/rederive_replays.py`, mirroring the repo's other scripts.
- Matches with `raw_response IS NULL` (pre-v3.18) are skipped and counted in the log — not
  locally fixable. If hybrid re-ingestion later refreshes their raw responses, re-running this
  same script fixes them too.
- Normal ingestion (`_ingest_one_folder`) also starts stamping `parser_version` for new
  matches.
- **No consumer changes**: coaching signals, Impact Score, match history/detail, and
  `replay_match_player_summary` all read these tables and get corrected numbers automatically
  (the view's `SUM`/`CASE` logic is already NULL-safe).

## Testing + eval

- **TDD on the pure functions** (`tests/data/test_replay_ingest.py`): update fixture
  expectations to the gameEvents ground truth (22 total kills, not 10 — including GreasyJam's
  specific missing kills from #58). New cases: unparseable kill text → skipped + logged;
  telemetry guard → NULL accuracy family; shooter-telemetry-missing → NULL
  `first_shooter`/`outcome`; `headshot` flag propagation; killer-less death counted from
  `deathTimings`.
- **Backfill test** follows existing `tests/db/` patterns.
- **Eval**: run both suites after the backfill. Live-smoke `match_history`/`match_detail`
  cases whose expected values embed old undercounted kills get re-seeded — they were
  faithfully asserting wrong data. CHANGELOG documents scores plus the data correction.
- **Live verification** (the #58 repro): "How did I perform last match?" for GreasyJam should
  narrate 2 kills in the Osa round and 1 kill in the Lesion round, matching r6data's analyzer.

## Known limitations (accepted)

- Shot-accuracy stats remain undercount-prone where telemetry is partially missing but the
  guard can't detect it (a victim with missing telemetry who fired shots we never saw). Full
  accuracy repair requires re-parsed uploads (hybrid-replay-ingestion path), out of scope.
- Per-kill weapon attribution is not in stored data at all (relevant to #60's killfeed, not
  this fix).
- Pre-v3.18 matches (NULL `raw_response`) keep their old undercounted rows.
