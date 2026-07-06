# Rich Match-Detail Answers from Replay Data — Design Spec

**Date:** 2026-07-05
**Status:** Approved (brainstormed with user; Approach A chosen from two candidates)
**Branch:** not yet created — implementation starts fresh off master

## Problem

`get_match_history()` (`agent/replay_ingest.py`) returns one row per ingested match: map, kills,
deaths, shots fired/hit, accuracy, rounds played — a thin per-match aggregate. Asking "how did I
do in my last match?" gets this summary and nothing more. The user wants a rich answer instead:
enough data to compute (and eventually chart) round-by-round K/D, headshot %, which weapon was
used, whether the round was a clutch, whether kills were traded, and whether engagements were won
by seeing the opponent first or lost by getting caught off guard — plus a short AI-written summary
of the match. "Any question about a match we have saved from a `.rec` should use the `.rec`-derived
data," not r6data's live player-stats API.

Investigation during this brainstorm found the raw r6data replay-upload response already contains
most of what's needed, but it is **never persisted** — `_ingest_one_folder()` (`agent/replay_ingest.py`)
uses it in memory to populate `replay_operator_round_stats`/`replay_engagements`, then discards it.
Concretely, per hit: `hits[].headshot` (bool) — fully available, currently unused. Round-level
`analysis.outcome` (`winningTeam`, `attackersDead`, `defendersDead`) plus `analysis.deathTimings`
(per-player death order/timestamps) are enough to derive clutches after the fact — no direct
"isClutch" field exists, but the underlying data is complete. `analysis.trades[]` is structurally
present for traded-kill detection (empty in the one sample fixture available, which had zero trade
situations — not evidence the field doesn't work). Weapon-per-round lives in `header.players[].loadout`,
a different top-level key than `analysis`, not currently read at all. A pre-formatted human-readable
event log (`analysis.gameEvents`) exists and is free narrative material for a match summary.

A broader field-by-field pass (see the fork investigation recorded in this session, not repeated
here) found several other raw fields (`operatorSwaps`, `reinforcements`, `destructionEvents`,
`equipmentSwitches`, `cameraFrames`, `droneEvents`, etc.) that are either redundant with data
already captured, empty in the one available sample, or clearly replay-viewer telemetry rather
than player-facing coaching stats. None of these are in scope for this pass — see "Out of scope."

Because the raw response is discarded today, **any future derivation change requires re-uploading
the same `.rec` files** to add data for already-ingested matches — expensive against r6data's
scarce, already-limited replay-upload quota (the same constraint behind the approved-but-unbuilt
`hybrid-replay-ingestion` spec). This spec closes that gap going forward.

## Decision

**Approach A — structured derived columns, plus persisting the raw response for future-proofing
and narrative text.** Rejected alternative:

- **B — JSONB-only, parse on demand.** Skip new structured columns; parse the raw response live
  whenever a match-detail question is asked. Rejected: breaks the moment anyone wants to aggregate
  across rounds/matches (e.g. "what's my clutch rate over my last 20 rounds" needs real SQL over
  structured columns, not per-row blob parsing), and fights this project's established pattern
  everywhere else (`replay_operator_round_stats`, `replay_engagements`, `get_coaching_signals()`) of
  deterministic, queryable columns rather than ad-hoc computation at answer time.

Scope decisions made during the brainstorm, each confirmed with the user:
- **Persist the raw response going forward** (new `raw_response JSONB` column), not backfilled for
  already-ingested matches — matches the existing precedent set by `blue_score`/`orange_score`
  (added in v3.18, also not backfilled).
- **In scope for derived stats:** headshot %, clutch detection, per-round weapon (not originally
  requested, but essentially free once already extending this derivation code, and cross-references
  cleanly with the existing `weapons` reference table), and traded-kill detection.
- **Explicitly deferred, not investigated further:** gadget-use tracking. The candidate raw fields
  (`droneEvents`, `equipmentSwitches`, `destructionEvents`) were empty or low-value in the one
  sample match available — inconclusive with n=1, not ruled out, just not pursued this pass.
- **Trust `analysis.trades[]` as-is** rather than deriving traded kills from timing heuristics —
  user's explicit call, since an empty array in a round with zero actual trades is expected
  behavior, not evidence the field is broken.
- **Viz UI (a toggleable round-by-round table/chart) is explicitly out of scope for this spec** —
  it depends on this backend work existing first, and is expected to be designed alongside the
  broader viz brainstorm tracked in GitHub issue #8.

## Design

### 1. Schema changes (`db/schema.sql`)

```sql
ALTER TABLE replay_matches ADD COLUMN IF NOT EXISTS raw_response JSONB;

ALTER TABLE replay_operator_round_stats ADD COLUMN IF NOT EXISTS headshots INTEGER NOT NULL DEFAULT 0;
ALTER TABLE replay_operator_round_stats ADD COLUMN IF NOT EXISTS headshot_pct NUMERIC(5,2);
ALTER TABLE replay_operator_round_stats ADD COLUMN IF NOT EXISTS primary_weapon TEXT;
ALTER TABLE replay_operator_round_stats ADD COLUMN IF NOT EXISTS secondary_weapon TEXT;
ALTER TABLE replay_operator_round_stats ADD COLUMN IF NOT EXISTS is_clutch BOOLEAN NOT NULL DEFAULT FALSE;

ALTER TABLE replay_engagements ADD COLUMN IF NOT EXISTS is_trade BOOLEAN NOT NULL DEFAULT FALSE;
```

`headshot_pct` is precomputed and stored at ingestion time, mirroring the existing
`shot_accuracy_pct` convention: `headshots / shots_hit * 100` (of the shots that connected, what
fraction hit the head), `NULL` when `shots_hit` is 0 — "landed zero shots" is not the same as
"landed shots, none to the head," matching this codebase's existing convention for
`shot_accuracy_pct`.

All five new `replay_operator_round_stats`/`replay_engagements` columns default to `0`/`FALSE`
rather than `NULL`, since they're always computable from data present on every real hit/death
event — unlike `shot_accuracy_pct`, there's no "undefined denominator" case here. `raw_response`
is the one nullable addition, by design: `NULL` for every match ingested before this ships.

### 2. Derivation changes (`agent/replay_ingest.py`)

- `derive_operator_round_stats(round_data)` gains headshot counting: among the same
  `distinct_hits` set already used for shots-hit/kills (deduplicating the DBNO/kill-confirmation
  double-entry), count entries where `headshot == True`, grouped by shooter index — the natural
  extension of the existing dedup logic, not a new pass over raw hits.
- The same function additionally reads `round_data["header"]["players"]` (a sibling of
  `round_data["analysis"]`, not nested under it) to pull each player's `loadout.primaryWeapon`/
  `loadout.secondaryWeapon`, joined to the analysis-side player list by username.
- New clutch derivation (either a new pure function `derive_clutches(round_data) -> Dict[str, bool]`
  or folded into `derive_operator_round_stats` — implementer's call, whichever keeps the function
  focused): reconstruct each team's alive-count over time from `analysis.deathTimings` (ordered by
  timestamp) and team rosters (`teamIndex` per player, already available). A player is a clutch for
  the round if and only if: they become the sole living member of their team at some point in the
  round, at least one opponent is alive at that moment, they personally survive to the round's end,
  and their team is `analysis.outcome.winningTeam`.
- `derive_engagements(round_data)` gains `is_trade`, read directly from whether a given kill
  appears in `analysis.trades[]` — exact field shape TBD, flagged as an open item below.
- `_ingest_one_folder()` stores the full raw `response` dict (from `live_client.upload_replay()`)
  into `replay_matches.raw_response` on every future ingestion.

### 3. New answer-layer function (`agent/replay_ingest.py`)

```python
def get_match_detail(username: str, match_id: Optional[str] = None) -> Optional[dict]:
    """
    Rich round-by-round detail for one match -- the given match_id, or username's most recent
    ingested match if match_id is None. Returns None if no matching match exists.
    {"match_id", "played_at", "map", "mode", "blue_score", "orange_score",
     "rounds": [{"round_number", "side", "operator", "primary_weapon", "secondary_weapon",
                 "kills", "deaths", "shots_fired", "shots_hit", "shot_accuracy_pct",
                 "headshots", "headshot_pct", "is_clutch"}, ...],
     "engagements": [{"round_number", "player_a", "player_b", "first_shooter", "winner",
                       "outcome", "is_trade"}, ...],
     "play_by_play": [str, ...]}  # human-readable lines parsed from raw_response at answer time
    """
```

`play_by_play` is the one place raw JSON gets parsed at answer time rather than queried from
structured columns — it's narrative text, not an aggregatable stat, and only exists for matches
ingested after this ships (`raw_response IS NOT NULL`). `get_match_history()` is unchanged.

### 4. Routing (`agent/agent.py`)

`answer_match_history()` already receives `classification["match_count"]`, which the router
already sets to `1` for "my last match"-style phrasing (confirmed against the existing
`live_my_last_match_backfill` eval case). No router/classification schema change is needed: when
`match_count == 1`, dispatch to a new detail-shaped path calling `get_match_detail()` instead of
the existing list-shaped `get_match_history()` call. `match_count > 1` or `None` (a list of
several/all matches) keeps today's behavior unchanged.

### 5. Narration

A new purpose-built explanation step, mirroring how the Impact Score feature added
`EVALUATION_EXPLANATION_SYSTEM_PROMPT`/`_explain_evaluation()` rather than overloading the
generic `narrate_rows()` (which expects a flat row list, not this answer's nested
match/rounds/engagements/play-by-play shape). Produces the "brief summary" from the structured
round data plus play-by-play, following the same never-block-the-answer contract as every other
explanation step in this codebase (falls back to no explanation, never fails the whole response).

## Out of scope (stated deliberately)

- The round-by-round toggleable table/chart UI — depends on this backend work shipping first;
  expected to be designed alongside GitHub issue #8's broader viz brainstorm.
- Gadget-use tracking — investigated, inconclusive (empty/low-value fields in the one sample
  match available), not pursued this pass. Revisit if a differently-shaped match sample shows
  these fields populated meaningfully.
- Backfilling `raw_response` (or any new derived column) for already-ingested matches — would
  require re-uploading `.rec` files against the scarce replay-upload quota. Deliberately not done;
  matches the existing `blue_score`/`orange_score` precedent.
- Any change to `live_client.py`, the player-scoped live-stats path, or `get_coaching_signals()` —
  this work touches only the replay-ingestion/derivation side.
- Re-deriving traded kills from a timing heuristic — only pursued if real evidence surfaces that
  trusting `analysis.trades[]` directly produces wrong results.

## Open items to verify during implementation

- **`analysis.trades[]`'s populated shape is unverified.** The only fixture available
  (`_replay_response.json`) has an empty array in every round (zero real trades occurred). Before
  finalizing `is_trade` parsing, find or capture a real match with an actual trade and confirm the
  field's key names and how a trade maps back to a specific kill in `hits[]`.
- **Exact join key between `analysis.players[]` and `header.players[].loadout`** for weapon
  extraction — likely `username`, but confirm during implementation (the two player lists live
  under different top-level keys and haven't been cross-referenced by any existing code).
- Whether `derive_clutches` should be its own pure function or folded into
  `derive_operator_round_stats` — implementer's call once the exact logic is written; both keep
  the module's existing "pure derivation functions, no DB/API access" pattern intact.

## Error handling summary

| Case | Behavior |
|------|----------|
| `get_match_detail()` called for a match/user with no ingested data | Returns `None`, matching `get_coaching_signals()`'s existing None-means-no-data convention |
| Match ingested before this ships (`raw_response IS NULL`) | `play_by_play` is empty/omitted; every structured column (headshots, is_clutch, etc.) is whatever default was written at that match's original ingestion time (0/FALSE, since those columns didn't exist yet and get backfilled as their defaults by the `ALTER TABLE ADD COLUMN` itself) |
| Match-detail explanation LLM call fails or returns unusable output | Falls back to no explanation, structured data still returned — same pattern as every other explanation step in this codebase |
| `analysis.trades[]` shape turns out different than expected during implementation | Escalate as a plan deviation before guessing at a parse; do not silently produce a wrong `is_trade` value |
