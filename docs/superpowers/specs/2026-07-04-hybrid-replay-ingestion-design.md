# Hybrid Replay Ingestion (local r6-dissect + r6data) — Design

**Date:** 2026-07-04
**Status:** Superseded by `docs/superpowers/specs/2026-07-20-rec-parser-ingestion-design.md`
(issue #66) — r6-rec-parser covers everything this design's local-parse half would have, plus
shots/hits/weapons/positions this design explicitly scoped out.

## Problem

All replay-derived data (shot accuracy, engagements, coaching signals) comes from the
r6data match-replay upload endpoint. That endpoint has a **lifetime cap of ~50 match
uploads**. When the quota runs out, the replay pipeline dies with it. We need a
quota-free way to get per-match data from the `.rec` files we already have on disk.

## Investigation findings (2026-07-04 spike, real data)

- **r6data's parser is proprietary** (`parserEngine: r6data-parser`). Its `shots`/`hits`
  arrays (per-shot timestamps, positions, damage) are not reproducible with any
  open-source tool. No project has cracked shot-level parsing.
- **[r6-dissect](https://github.com/redraskal/r6-dissect)** (MIT licensed, Go, CLI +
  library) is the only mature open-source `.rec` parser. It extracts: match UUID
  (the same Ubisoft UUID r6data reports as `matchID`), map/gamemode/timestamp,
  players with operator + team index, kill feed (killer, victim, headshot flag,
  `timeInSeconds`), and per-player match stats. **No shots/hits** — that is on its
  roadmap, unstarted. Upstream has been quiet since Sept 2025 (Y10S3 on `main`,
  latest release v0.24.0 = Y10S1).
- **Spike against the user's 30 real match folders (all July 2026, current season)
  with stock v0.24.0:** 5/30 parse. 24 failures are all
  `panic: role unknown for operator ID <n>` — a stale hardcoded operator table.
  1 failure is a deeper parse error (`index out of range`). The container format
  itself still parses.
- Conclusion: a **one-line fork patch** (unknown operator → return "unknown" instead of
  panic) built from source should parse ~29/30 current matches and is immune to all
  future operator additions (we do not use the role field). Go toolchain is required
  to build (not currently installed; `winget install GoLang.Go`).

## Goals

1. Every new match is ingested **locally (dissect) AND uploaded to r6data** while quota
   lasts ("both, while it lasts"). The day the quota dies, nothing changes structurally.
2. Previously skipped backlog folders still on disk are ingested locally (never uploaded).
3. New **quota-proof coaching signals** from kill-feed data: headshot rate, opening
   kill/death rate, trade rates.

## Non-goals

- No local shot-level parsing (shots fired / accuracy / first-shooter for
  dissect-sourced matches). Explicit permanent limitation unless upstream ships it.
- No automatic quota-exhaustion detection (error shape unknown until we hit it);
  manual kill-switch instead.
- No changes to the existing shot-accuracy / first-shooter signal logic.

## Architecture

Follows the codebase's "single door" pattern (`model.py` for LLM, `live_client.py`
for r6data HTTP):

```
Match-* folder on disk
   ├── dissect_client.parse_match()  ──> tools/r6-dissect.exe (patched fork, subprocess)
   │        └── match JSON ──> derive_local_round_stats() / derive_local_engagements()
   └── live_client.upload_replay()   ──> r6data API (while quota lasts)
            └── response  ──> derive_operator_round_stats() / derive_engagements()  [existing]
                     both write ──> replay_matches / replay_operator_round_stats / replay_engagements
```

### New components

| Component | Responsibility |
|---|---|
| `tools/r6-dissect.exe` | Patched fork binary, built once from a pinned commit. |
| `tools/build_dissect.ps1` | Reproducible clone/patch/build script (documents fork remote + pinned commit). |
| `agent/dissect_client.py` | Only place that shells out to the exe. `parse_match(folder: Path) -> dict`; raises `DissectError` on nonzero exit/bad JSON. Exe path from `R6_DISSECT_PATH`, default `tools/r6-dissect.exe`. |
| `derive_local_round_stats(round_json)` | Pure. Per player per round: username, operator, side (teamIndex → team role, `Attack`→`Attacker`), kills/deaths from kill feed (deduplicated by victim), headshots. `shots_fired`/`shots_hit`/`shot_accuracy_pct` = NULL. |
| `derive_local_engagements(round_json)` | Pure. One row per kill-feed Kill event: player_a (killer), player_b (victim), winner=killer, `time_in_seconds`, `headshot`, `kill_sequence` (feed order). `first_shooter`/`outcome` = NULL (needs shot data). |

Dissect-sourced `replay_matches` rows leave `blue_score`/`orange_score` NULL: dissect
reports teams as "YOUR TEAM"/"ENEMY TEAM" with no defined mapping onto r6data's
blue/orange convention. Backlog local ingests are written with `upload_attempts = 3`
(already exhausted) so the `upload_attempts < 3` retry rule never uploads them.

### Fork patch (scope of the fork)

Single behavioral change in `dissect/operator_roles.go` (+ wherever operator-name
lookup can panic): unknown operator ID returns a sentinel ("unknown") instead of
panicking. Candidate for an upstream PR. Fork pinned by commit hash in
`build_dissect.ps1`; no ongoing tracking of upstream required unless the container
format changes.

## Ingestion flow (per folder, inside `sync_replays()` on every CLI launch)

1. **Local parse first, always.** Success → write `replay_matches`
   (`source='dissect'`), round stats, engagements; status `local_only`.
2. **Upload to r6data** if uploads enabled (`R6DATA_REPLAY_UPLOADS` != `off`) and the
   folder is not backlog. Success → replace that match's rows with r6data-derived rows:
   upsert `replay_matches` (`source='r6data'`), DELETE children (existing
   `ON DELETE CASCADE` semantics), re-insert. Status `success`.
3. **Upload failed, local succeeded** → stays `local_only`; increment
   `upload_attempts`; retried on later launches while `upload_attempts < 3`, then
   terminal.
4. **Both failed** → status `failed`, retried next launch (unchanged from today).
5. **Backlog** (`skipped_backlog` rows whose folders are still on disk, and all
   folders found on a first-ever run): local parse only, never uploaded. Status
   `local_only` on success; remains `skipped_backlog` if the folder is already gone
   or dissect fails on it.

`plan_ingestion()` action vocabulary changes from `skip_backlog | ingest` to three
actions: `ingest_local` (backlog/first-run), `ingest_full` (new folder, local +
upload), and `retry_upload` (see below). Two eligibility changes to the current
"already seen means never revisited" rule:

- `skipped_backlog` rows are **re-eligible** (action `ingest_local`) as long as their
  folder still exists on disk — this is what makes the historical backlog ingestible.
- `local_only` rows with `upload_attempts < 3` are re-eligible for **upload only**
  (action `retry_upload`): the retry re-attempts the r6data upload but does not
  re-run local parsing or re-derive the already-written dissect rows.

`success`, `failed` (retried as today), and exhausted `local_only` rows behave as before.

### Match identity

Both parsers read the same Ubisoft match UUID from the replay header (verified in
spike). `match_id` remains the shared primary key; dual ingestion upserts the same
row rather than duplicating.

## Schema changes

`db/schema.sql` updated in place **plus** `ALTER TABLE` migration statements for the
existing DB (delivery mechanism decided in the implementation plan):

- `replay_operator_round_stats`: `shots_fired`, `shots_hit` → **drop NOT NULL**
  (NULL = "source has no shot data", distinct from 0). Add `headshots INTEGER`
  (available from both sources; r6data `hits[].headshot`, dissect kill feed).
- `replay_engagements`: add `time_in_seconds NUMERIC` (kill time within round),
  `headshot BOOLEAN`, and `kill_sequence INTEGER` (0-based chronological rank of the
  kill within its round). Populated by **both** sources going forward.
  **Clock caveat (verified empirically):** r6data timestamps are *elapsed* seconds
  (count up — confirmed via `timerTicks.elapsedSecs` and ascending `deathTimings`),
  while dissect kill-feed timestamps are the *displayed countdown* (count down).
  `time_in_seconds` therefore stores each source's native value; cross-source logic
  must use `kill_sequence` for ordering (dissect = feed order, r6data = ascending
  elapsed time) and absolute time deltas for windows, which work in either direction.
- `replay_matches`: add `source TEXT NOT NULL DEFAULT 'r6data'`
  (`'r6data' | 'dissect'`).
- `ingested_replays`: add `upload_attempts INTEGER NOT NULL DEFAULT 0`; status
  vocabulary gains `'local_only'`.

Existing r6data-sourced rows keep NULL in the new columns (backfill is possible from
`_replay_response.json`-style data but is out of scope).

## New coaching signals (`get_coaching_signals()`)

All computed from `replay_engagements` (+ round stats), so they work for both sources
and keep accumulating after quota death. All follow the existing pattern: gated on
minimum sample sizes, fold to absent rather than erroring.

| Signal | Definition | Gate |
|---|---|---|
| Headshot rate | headshot kills / kills, overall + per side | `MIN_KILLS_FOR_HEADSHOT_RATE = 10` |
| Opening kill/death rate | round's first kill = `kill_sequence = 0` row per (match, round). % of user's rounds where user was opening killer / opening victim. Rounds from matches without `kill_sequence` data (pre-migration rows) are excluded from both numerator and denominator | `MIN_COACHING_ROUNDS` (existing, 10) |
| Trade rates | a kill is "traded" if the killer dies within `TRADE_WINDOW_SECS = 10.0` of it, using **absolute** time delta (a dead player cannot get a later kill, so the absolute window only matches genuine trades; absolute deltas work on both the countdown and elapsed clocks). Report: % of user's deaths that were traded; % of user's kills after which user died within the window | `MIN_ENGAGEMENTS_FOR_WIN_RATE` (existing, 5) per bucket |

Rows with NULL `time_in_seconds` (pre-existing r6data rows) are excluded from
opening/trade computations.

Existing shot-accuracy and first-shooter signals: unchanged; they operate on
`shots_fired IS NOT NULL` rows only and stop growing post-quota.

## Error handling

- Exe missing/not built: log one line, skip local parsing; pipeline behaves exactly
  as today. Never blocks `answer()`.
- Dissect fails on a folder (e.g. the 1/30 deep parse error): still attempt the
  r6data upload (their parser is newer). Both fail → `failed`.
- `sync_replays()` keeps its never-raises contract; all new paths resolve to a status.

## Testing

- Fixture: trimmed dissect match JSON (from the spike's successfully parsed match)
  committed under `tests/`.
- Pure-function tests for `derive_local_round_stats` / `derive_local_engagements`
  (mirroring `tests/test_replay_ingest.py` style — no DB/subprocess).
- `plan_ingestion` tests for the new action vocabulary and upload-retry counting.
- Signal tests with hand-built engagement rows (opening kill, traded death,
  headshot rate; NULL-timestamp exclusion).
- One integration test for `dissect_client.parse_match`, skipped when the exe is
  absent.

## Risks

- **Upstream format break:** a future season changing the container format (not just
  operator tables) would break local parsing until the fork is updated by us or
  upstream. Historically rare; accepted.
- **~1/30 matches unparseable locally:** post-quota these matches are lost to the
  pipeline. Accepted.
- **Kill-feed kills vs r6data kills may differ at the margin** (DBNO handling,
  disconnects). The replace-on-upload rule means r6data data wins whenever available,
  so discrepancies only persist for local-only matches.

## Attribution

r6-dissect is MIT-licensed; credit redraskal/r6-dissect in README (alongside the
existing Kaggle CC BY-SA attribution) once implemented.
