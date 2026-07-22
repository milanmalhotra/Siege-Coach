# Positioning Approach Signal — Hold vs. Wide-Swing (Issue #68)

**Status:** Approved, not yet implemented

**Context:** Issue #68 tracks deriving coaching signals from r6-rec-parser's position/yaw traces
(`recparser/positions.py`), unblocked by the v3.31 rec-parser-ingestion work (#66). r6data's own
positions were proven 4–12m wrong/stale during the #55 engagement-map POC (2026-07-12), which is
what originally left "swing-vs-hold, wall-hugging" analysis blocked-on-upstream. That block is
stale: r6-rec-parser's `positions.py` decodes real, validated per-tick `(t, x, y, z)` position
traces and sparse `(t, deg)` yaw traces, attributed to real usernames via a documented confidence
model (`binding` / `death-time` / `elimination`).

This data is not new to the database — since v3.31, `_ingest_one_folder()` stores the full
`parse_match_local()` output (including every round's `positions` block, at native ~144Hz, no
resampling) in `replay_matches.raw_response` for every rec-parser-sourced match. Nothing has read
that data since. This pass is purely "derive a signal from data already sitting in the DB," not a
new ingestion or schema change.

Related: #55 (engagement map — separate track, re-tested 2026-07-22 and found the same position
data gives accurate kill/death snapshots; queued behind this issue), #69 (the eventual "why do I
keep losing gunfights" narrative this signal feeds into), #22 (match-detail round-by-round
breakdown — a plausible future home for a per-engagement view of this signal, out of scope here).

## In scope for this pass

- A new **"positioning_approach" signal**, computed inside the existing `get_coaching_signals()`
  (Phase 3.5.2, shipped v3.14) alongside its current three signals (shot accuracy trend,
  first-shooter win rate, weakest map) — same function, same dict, same additive-gating
  philosophy, not a new parallel call site.
- For every `replay_engagements` row involving `username` (as `player_a` or `player_b`) whose
  match is `source = 'rec-parser'` with a non-null `raw_response`:
  1. Fetch that match's `raw_response` once per match_id (cached within the `get_coaching_signals()`
     call — a match can contribute many engagements, and `raw_response` is large at native
     sampling rate; re-fetching/re-parsing per engagement would be wasteful).
  2. Look up `raw_response["rounds"][round_number]["positions"]["players"]` for an entry matching
     `username`, pulling its `trace` and `yaw` lists.
  3. Filter both to the window `[time_in_seconds, time_in_seconds + WINDOW_SECS]` — the countdown
     clock's "before the kill" direction, matching `derive_local_engagements()`'s own window
     convention (higher countdown value = earlier in real time).
  4. Compute a movement-intensity score from position displacement + cumulative absolute yaw
     delta within that window.
  5. Classify: score below a low threshold → **"holding"**; above a high threshold →
     **"swinging"**; in between → excluded from this signal (not forced into either bucket — same
     honesty-over-guessing pattern the codebase already uses for `first_shooter = None`
     engagements).
- Bucket results into holding/swinging, each reporting `{"win_rate": float, "engagements": int}` —
  same shape as the existing `first_shooter_win_rate` field.
- `"positioning_approach"` added to `get_coaching_signals()`'s return dict: `None` if either
  bucket is under a minimum engagement-count threshold (mirrors `first_shooter_win_rate`'s
  existing `MIN_ENGAGEMENTS_FOR_WIN_RATE` gate), otherwise the two-bucket dict above.
- `EVALUATION_EXPLANATION_SYSTEM_PROMPT` (`siege_coach_backend/agents/evaluation_flow.py`) gains
  rules for using `positioning_approach` additively when present — same treatment the original
  three signals got when they shipped.

## Explicitly out of scope

- **Wall-corner / map-geometry detection.** The issue title's literal "swinging around a wall"
  would need per-map calibration — the same problem #55 already spent real effort solving.
  Deferred; this pass uses a geometry-free movement-intensity score instead (displacement + yaw
  delta only).
- **Per-match/round detail surfacing** — a UI or query showing which specific engagements in one
  match were classified hold vs. swing. This pass only produces an aggregate win-rate signal for
  the coaching narrative; a per-engagement detail view is a natural future extension once #22's
  match-detail UI exists, not built here.
- **Pitch (vertical look angle)** — not decoded anywhere in r6-rec-parser; confirmed absent via
  `grep -n "pitch" recparser/*.py` returning nothing. Out of reach for this signal regardless of
  scope choice.
- **#69's full narrative synthesis** (accuracy + positioning + recoil + headshot woven into one
  "why you're losing gunfights" answer) — this pass produces one ingredient signal; #69 is the
  separate umbrella feature that combines it with others.
- **Legacy r6data-sourced matches** — no `positions` data exists in their `raw_response` shape at
  all (a structurally different dict, no `"positions"` key). These matches simply don't
  contribute to this signal; no backfill or reprocessing attempted.

## Architecture

```
get_coaching_signals(username)
  ... existing 3 signals: shot_accuracy, first_shooter_win_rate, weakest_map (UNCHANGED) ...
  -> query replay_engagements for username, joined to replay_matches to filter
     source = 'rec-parser' AND raw_response IS NOT NULL
  -> for each qualifying engagement:
       - fetch/cache that match's raw_response (once per match_id)
       - locate round_number's positions.players[username] trace + yaw
       - filter to the pre-kill window via time_in_seconds
       - score = displacement + cumulative |yaw delta|
       - classify hold / swing / excluded
  -> bucket by classification, compute win_rate + engagement count per bucket
  -> "positioning_approach": {"holding": {...}, "swinging": {...}} | None
     (None if either bucket < MIN_ENGAGEMENTS_FOR_POSITIONING)
  -> returned as a 4th field in get_coaching_signals()'s existing dict
  -> answer_evaluation() / _explain_evaluation() (unchanged call sites) pass the
     enriched dict into the LLM explanation step; EVALUATION_EXPLANATION_SYSTEM_PROMPT
     gains rules for folding positioning_approach in additively, same as the other 3
```

### Components

- **`siege_coach_backend/data/replay_ingest.py`**: `get_coaching_signals()` gains the new
  computation; a new helper (e.g. `_classify_positioning_approach(trace, yaw, window_start,
  window_end) -> "holding" | "swinging" | None`) does the scoring/classification in isolation,
  testable against fixture trace/yaw data without a DB. New constants:
  `MIN_ENGAGEMENTS_FOR_POSITIONING`, hold/swing movement-score thresholds, and a window-length
  constant (proposed: reuse `ENGAGEMENT_WINDOW_SECS = 5.0`, already used for first-shooter
  derivation — see "Open items" below).
- **`siege_coach_backend/agents/evaluation_flow.py`**: `EVALUATION_EXPLANATION_SYSTEM_PROMPT`
  gains rules for `positioning_approach`. `_explain_evaluation()` itself needs no code change —
  it already forwards whatever `get_coaching_signals()` returns.
- **No schema changes** — `raw_response` already carries the positions data (stored since v3.31,
  unused until now).
- **No router changes.**

## Data quality & gating

- **Source filter**: only `source = 'rec-parser'` matches with non-null `raw_response`
  contribute. Legacy r6data-sourced matches are silently skipped for this signal (not an error,
  just no contribution) — consistent with how `first_shooter = None` engagements already get
  excluded from `first_shooter_win_rate` rather than miscounted.
- **Missing vs. genuinely still**: r6-rec-parser's position keyframes and yaw events go silent
  while a player is stationary (documented in `positions.py`) — so "no trace/yaw events inside
  the window" is a valid, honest **"holding"** signal, not missing data. But this is only valid
  when the player has *some* trace data elsewhere in that round; if `positions.players` is
  missing the player's entry entirely (pawn attribution failed for that round — a real, documented
  failure mode in `attribute_pawns()`), that engagement is skipped for this signal rather than
  defaulted to "holding".
- **Ambiguous middle scores** are excluded from the signal entirely (not forced into either
  bucket) — same honesty-over-forced-classification precedent as `first_shooter = None`.
- **Thresholds**: `MIN_ENGAGEMENTS_FOR_POSITIONING` proposed at 5 (mirrors the existing
  `MIN_ENGAGEMENTS_FOR_WIN_RATE = 5`), gating each bucket independently. The two movement-score
  thresholds separating hold/normal/swing need calibration against real trace data — proposed
  starting point, not pinned, per "Open items" below.

## Error handling

`get_coaching_signals()` keeps its existing never-raise contract. Any per-engagement failure
(malformed `raw_response`, missing round index, unexpected JSON shape, a match whose `raw_response`
doesn't parse as expected) is caught and that engagement is excluded from `positioning_approach`
only — it must never null out or otherwise affect the other three signals, and must never raise
out of `get_coaching_signals()` itself. Same "any DB error or missing data folds into None/skip,
never surfaces as a user-facing error" contract as every other live-data function in this
codebase.

## Testing

- Unit tests for `_classify_positioning_approach()` against fixture trace/yaw data: a clear-hold
  case (no/minimal events in-window), a clear-swing case (high displacement + yaw delta), an
  ambiguous-middle case (excluded, returns `None`), and a missing-trace case (player entry absent
  from `positions.players` — excluded, not defaulted to "holding").
- `get_coaching_signals()` test coverage: `positioning_approach` appears with the correct
  win-rate/engagement-count shape when enough qualifying rec-parser-sourced engagements exist;
  returns `None` when under threshold; unaffected when a username has zero rec-parser-sourced
  matches (all-legacy-data case, common for older usernames).
- Regression coverage: existing `get_coaching_signals()` tests (shot accuracy / first-shooter /
  weakest map) must remain byte-for-byte unaffected by this addition.
- No new eval cases — same rationale as the original coaching-signals feature: replay data is
  still too sparse for a reliable exact-value eval case; unit-tested only for now.

## Open items to verify during implementation

- Exact movement-score thresholds (hold-below / swing-above) — need calibration against real
  trace data from actual matches, not guessed upfront. Same spirit as the original
  coaching-signals spec leaving `MIN_COACHING_ROUNDS` for empirical tuning.
- Whether `WINDOW_SECS` should reuse `ENGAGEMENT_WINDOW_SECS = 5.0` as-is, or use a longer window
  specific to movement analysis — a wide swing's windup plausibly starts earlier than a
  gunfight's shot-timing window needs. Sanity-check against real traces before committing to a
  shared constant vs. a new `POSITIONING_WINDOW_SECS`.
- `MIN_ENGAGEMENTS_FOR_POSITIONING`'s proposed value of 5 (mirroring `MIN_ENGAGEMENTS_FOR_WIN_RATE`)
  should be sanity-checked against realistic near-term rec-parser-sourced engagement volume,
  same as the original spec's threshold-verification precedent.
- Whether displacement and yaw-delta should be combined as a simple sum, a weighted sum, or
  require both to independently cross their own thresholds — the simplest (sum) approach is the
  starting assumption but not load-bearing to the design; worth checking against a few real
  hold/swing examples during implementation.
