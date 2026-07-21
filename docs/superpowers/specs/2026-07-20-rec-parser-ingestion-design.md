# r6-rec-parser Ingestion (Phase 4 / issue #66) — Design

**Date:** 2026-07-20
**Status:** Approved (design), not yet planned/implemented
**Related issues:** #66 (this work), #55 (positions map — separate future sub-project, unblocked
by this one), #60 (killfeed + scoreboard — separate future sub-project, unblocked by this one),
#58 (kill undercounting — already fixed independently in v3.30, unrelated root cause; not solved
by this work)

## Problem

All replay-derived data (shot accuracy, engagements, coaching signals) comes from r6data's
match-replay upload endpoint, which has a **lifetime cap of ~50 uploads**. That's the original,
still-unsolved motivation (`hybrid-replay-ingestion`, 2026-07-04, superseded — see below).

Separately, r6data's stored replay data has **no per-kill weapon attribution at all** (confirmed
absent from `raw_response` during the #58 fix) and **positions known to be 4-12m wrong**
(#55) — both structural limits of a proprietary parser we can't fix.

**r6-rec-parser** (`github.com/milanmalhotra/r6-rec-parser`, own repo, phases 0-3 shipped
2026-07-20) is a from-scratch, quota-free `.rec` parser: 100% eval parity on header/kills/
outcomes (matched against a patched r6-dissect), weapons/loadouts/hits/shots decoded via
original research, and player positions validated to centimeter accuracy on controlled
recordings. It supersedes the `hybrid-replay-ingestion` design (which planned a patched
r6-dissect subprocess — kill-feed only, explicitly "no shot-level parsing... permanent
limitation") because it covers everything dissect would have, plus shots/hits/weapons/positions
dissect never could.

## Goals

1. Every new match is ingested locally via r6-rec-parser, replacing r6data's replay-upload
   entirely for match-replay data (r6data's separate live-player-stats API is untouched).
2. Every match still on disk gets backfilled from r6-rec-parser, regardless of current source,
   as a *permanent* mechanism (triggered by parser-version mismatch), not a one-time pass — so
   future r6-rec-parser upgrades (e.g. #4/#6 fixes) refresh stored data automatically.
3. Per-round loadout (`primary_weapon`/`secondary_weapon`) and shot-accuracy data becomes
   available for the first time from any source. (Per-*kill* weapon attribution — a distinct,
   `replay_engagements`-level need — is explicitly deferred; see Non-goals.)

## Non-goals (this sub-project)

- Positions data is decoded by r6-rec-parser but **not ingested here** — feeds a separate future
  spec for #55's engagement map (needs new schema + a frontend feature, not just a data-source
  swap).
- Weapon-in-killfeed / full-lobby scoreboard shape work (#60) — the data this sub-project
  ingests unblocks it, but the query/API/UI work is #60's own spec.
- No changes to r6data's live-player-stats path (`answer_live`, Impact Score, etc.) — this is
  match-replay ingestion only.

## Architecture

In-process import, not a subprocess. The original hybrid design shelled out to `r6-dissect.exe`
because it's a compiled Go binary — there's no such constraint here. r6-rec-parser is pure
Python with zero runtime dependencies, and both repos already run Python 3.14.6 (Siege Coach's
`pyproject.toml` floor of `>=3.10` is stale against its actual venv and should be bumped to
`>=3.14` alongside this work, to be honest about the real requirement).

Siege Coach adds r6-rec-parser as an editable local dependency
(`pip install -e ../r6-rec-parser`, or path-pinned in `requirements.txt`) and calls
`recparser.match.parse_match(folder, strict=False)` directly. Follows the existing "single door"
convention (`r6data_client.py` for the HTTP API, `anthropic_client.py` for LLM calls): a new
`siege_coach_backend/clients/rec_parser_client.py` is the *only* place that imports `recparser`
directly.

```
Match-* folder on disk
   └── rec_parser_client.parse_match_local()  ──> recparser.match.parse_match() (in-process)
            └── match dict ──> derive_local_round_stats() / derive_local_engagements()
                     ──> replay_matches / replay_operator_round_stats / replay_engagements
```

Rejected alternative: a subprocess pattern (shell to `venv\Scripts\python -m recparser`, JSON
over stdout), mirroring `dissect_client.py`. Rejected because it adds serialization overhead and
a second failure mode for no benefit given same-interpreter compatibility — direct import gives
cleaner exceptions and simpler testing (mock the wrapper, no subprocess mocking).

## New components

| Component | Responsibility |
|---|---|
| `siege_coach_backend/clients/rec_parser_client.py` | Only place that imports `recparser`. `parse_match_local(folder: Path) -> dict`; raises `RecParserError` on any `StreamError`/`FileNotFoundError`/`ValueError` from the underlying parser, or on `ImportError` if r6-rec-parser isn't installed. |
| `derive_local_round_stats(round_json)` | Pure. Mirrors `derive_operator_round_stats()`'s output shape exactly. Kills/deaths from `matchFeedback` (the 100%-eval-parity kill feed — never from `hits[]`, matching the same "use the complete event stream, not per-hit telemetry" lesson #58 already established). `shots_fired`/`shots_hit`/`headshots` from `shots[]`/`hits[]` by shooter name, with the same NULL-family telemetry-unknown guard (a player with kills>0 but zero shots ever attributed to them by name). `primary_weapon`/`secondary_weapon` from `loadouts[]`. `is_clutch` ported from `derive_clutches()`, sourced from `matchFeedback` Kill events + `players[].teamIndex` + `teams[].won` instead of r6data's equivalent fields. |
| `derive_local_engagements(round_json)` | Pure. Mirrors `derive_engagements()`. `player_a`/`player_b`/`winner`/`headshot`/`time_in_seconds`/`kill_sequence` from `matchFeedback` Kill events (trusted). `first_shooter`/`outcome`: same window-based heuristic Siege Coach already has, now unblocked since real per-shot timing is available (the original hybrid design's non-goal, "no local shot-level parsing," no longer applies). |

## Data flow / ingestion model

Simpler than the original hybrid design's 3-action vocabulary (`ingest_local | ingest_full |
retry_upload`), which existed to manage r6data upload retries — no longer needed since we're not
uploading. One rule instead: **a folder needs (re-)ingestion whenever its stored
`parser_version` doesn't match r6-rec-parser's current `PARSER_VERSION`.** Covers
never-ingested folders, r6data-sourced legacy rows (backfill), and future r6-rec-parser
version bumps automatically — a permanent fix for staleness, not a one-time pass.

`_insert_derived_rows` splits into `_insert_derived_rows_r6data` (existing, unchanged) and
`_insert_derived_rows_local` (new), dispatched by `source`, rather than forcing both response
shapes through one function.

## Schema changes

| Table | Change | Why |
|---|---|---|
| `replay_matches` | Add `source TEXT NOT NULL DEFAULT 'r6data'` (`'r6data' \| 'rec-parser'`) | `parser_version` alone is ambiguous between the two systems' version strings (r6data's are like `"r6-parser-1.0.0"`, ours is bare `"0.2.0"`) — needed as an explicit, unambiguous column, not inferred from string shape. |
| `replay_matches` | Reuse existing `raw_response JSONB` for r6-rec-parser's full match JSON too | Keeps `rederive_stored_matches()`-style re-derivation source-agnostic — a future *derivation-logic* fix can re-run without re-parsing `.rec` files, for either source. |
| `replay_engagements` | Add `time_in_seconds NUMERIC`, `kill_sequence INTEGER` (`headshot` already exists, added in v3.30) | Needed for #60's timestamped killfeed later, useful now for ordering. **Clock caveat**: r6-rec-parser's kill timestamps are the countdown clock (matches r6-dissect); r6data's are elapsed/count-up. Cross-source ordering must use `kill_sequence`, not raw time deltas. |
| `ingested_replays` | No change | `parser_version`/`source` live on `replay_matches`; the reingest check joins through `match_id`. Old `'skipped_backlog'` rows are naturally swept up by the mismatch rule (no stored `parser_version` → always mismatches → gets ingested). |

**Explicitly deferred**: a `weapon` column on `replay_engagements` for #60's killfeed. Cheap to
add later given the shots/hits weapon linkage already exists in r6-rec-parser's output, but kept
out of this sub-project's scope — #60 pulls it in as part of its own spec.

## Known data-quality caveats (documented, not fixed here)

- **Weapon-name casing mismatch**: 22 of r6-rec-parser's 97 weapon names don't exactly match
  Siege Coach's `weapons.csv` encyclopedia (mostly casing — `"1911 TACOPS"` vs `"1911 Tacops"` —
  plus a handful of newer weapons absent from the stale Kaggle dataset entirely). `primary_weapon`/
  `secondary_weapon` are plain nullable `TEXT` with no FK, so this doesn't break ingestion, but
  any future feature joining against `weapons` for enrichment needs case-insensitive matching.
- **Blue/orange score**: r6-rec-parser (like r6-dissect) only knows "YOUR TEAM"/"ENEMY TEAM",
  with no defined mapping onto r6data's blue/orange convention — same limitation the original
  hybrid design already accepted. `blue_score`/`orange_score` stay NULL for rec-parser-only
  matches.
- **#4/#6 known limitations** (r6-rec-parser): non-lethal hit/shot shooter attribution can be
  `None` (no-kill-anchor case, #4) or rarely wrong in cross-firefight edge cases (#6, two
  confirmed instances across the research corpus, no safe general fix found after investigation).
  Does **not** affect the kill feed (`matchFeedback`), which is the same 100%-eval-parity source
  r6-dissect already validated — only per-hit/per-shot shooter attribution. Flows through as-is,
  same posture as r6data's own (unmeasured) imperfections; code comments link to the specific
  r6-rec-parser issues.

## Error handling

- `rec_parser_client.py` failures (not installed, or `parse_match` raises): caught by
  `_ingest_one_folder`'s existing try/except → `ingested_replays.status='failed'`, retried next
  sync pass. Existing r6data-sourced rows are untouched; never blocks `answer()`.
- Lenient-mode parser errors (`parse_match(folder, strict=False)`, a per-round decode issue, not
  a hard failure): match still ingests; `_errors` gets logged (count + listener names) but
  doesn't block ingestion.
- **Backfill UPDATE semantics**: backfilling an existing match does a **column-scoped UPDATE**,
  not a blind overwrite. `blue_score`/`orange_score` are only set from rec-parser data when
  currently NULL (never clobbered) — everything else (`map`/`mode`/`rounds_count`/
  `raw_response`/`parser_version`/`source`, all child rows) gets fully replaced.
  `source='rec-parser'` after backfill means "this governs the reingest-trigger going forward,"
  not "every column originated here" — a preserved legacy score is an intentional, documented
  exception, not a bug.
- Transactions: one match per transaction, mirroring `rederive_stored_matches()` exactly — a
  failing match rolls back and logs, never blocks the rest of the sync/backfill pass.

## Testing

- Pure-function tests for `derive_local_round_stats`/`derive_local_engagements`, mirroring
  `tests/data/test_replay_ingest.py`'s existing style (hand-built r6-rec-parser round dicts, no
  DB/subprocess) — including the telemetry-unknown guard and the preserved-score backfill case.
- A trimmed real r6-rec-parser match JSON fixture (from the Border sample) committed under
  `tests/fixtures/`.
- One integration test for `rec_parser_client.parse_match_local`, skipped if the real local
  sample is absent (matching r6-rec-parser's own `skipif` convention).
- Updated `plan_ingestion`/reingest-trigger tests for the new single-rule vocabulary.
- A weapon-name casing test asserting the known 22-name mismatch is a documented, non-blocking
  gap, not a silent regression.

## Attribution

r6-rec-parser mirrors r6-dissect (MIT, redraskal) for the known-format parts; credit already
lives in that project's own README. No new attribution obligation for Siege Coach beyond
crediting the r6-rec-parser project itself once linked publicly.
