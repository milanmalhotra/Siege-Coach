# Match History Routing — Design Spec

**Date:** 2026-07-04
**Status:** Shipped in v3.18 (brainstormed with user; Option C — SQL views + deterministic Python
query — chosen over open-ended LLM SQL generation and over a view-free hand-written query)
**Branch:** `match-history-routing`

## Problem

"Last N matches" style questions ("how did I do in my last 5 games?", "how'd I do last night?")
currently route to the live `season_history` stat_type, which answers season-level aggregates
from the r6data API — it has no concept of an individual match. Match-level data does exist
locally: `replay_matches`, `replay_operator_round_stats`, and `replay_engagements` (shipped in
Phase 3.5.5) hold per-match, per-round, and per-kill data from ingested `.rec` files. Nothing in
`router.py` or `agent.py` routes a natural-language question to these tables. This was flagged as
known-open item (1) in the v3.16 changelog entry (the other item, season playlist splitting, was
closed in v3.17 / branch `season-playlist-split`).

## Current data reality (checked directly against the local DB, 2026-07-04)

- 10 matches ingested total (`replay_matches`), all mode `QuickMatchBomb` — no ranked replays
  ingested yet. This is the free-tier upload quota (`ingested_replays` shows 40 folders
  scanned, 10 successful).
- GreasyJam appears in all 10; other players (teammates/opponents, e.g. Xquiset in 9 of 10) also
  appear, since replay ingestion captures every player in the match, not just one designated
  "local user."
- No win/loss field is captured anywhere in `replay_matches` or `replay_operator_round_stats`.
  `derive_operator_round_stats()` only ever reads `round_data["analysis"]["players"/"shots"/
  "hits"]`.
- Confirmed via R6Data's public API docs (`https://r6data.com/api-docs`, fetched during this
  brainstorm): the raw `response["match"]` object *does* contain `blue_score`/`orange_score`
  (overall match team scores) — `_ingest_one_folder()` simply never reads or persists them today.
  Per-round winning side and per-player blue/orange team identity are **not** documented in the
  round-level `header`/`analysis` objects, and side (Attacker/Defender) flips between halves
  while team identity does not — so match-level score does not by itself tell us whether a
  *specific named player* won. Confirming per-player team identity further would require either
  inspecting a raw live API response (real quota cost) or reading an unofficial wrapper library's
  source — not done, per the user's explicit choice below.

## Decisions (from brainstorm)

1. **Win/loss scope:** persist `blue_score`/`orange_score` at the match level (they're real,
   already-available data being silently dropped). Do **not** attempt per-player win/loss —
   team identity isn't confirmed available, and chasing it further wasn't worth the cost.
   The 10 existing matches are not backfilled; only future ingestions get real values.
2. **Player scope:** match-history questions work for **any** named player found in the replay
   data, not just a designated "local user" — consistent with how every other `live_player`
   stat_type already works for any named username.
3. **Default match count:** unqualified questions ("my recent matches") return **all ingested
   matches for that player** — no numeric default. `NARRATION_MAX_ROWS = 30` (existing, from
   v3.16) already bounds narration input if this ever grows large.
4. **Mode/playlist filtering:** built now (not deferred), but **no filter by default** — unlike
   `season_history`'s "default to ranked" (a sensible default there, since most real segments
   are ranked), defaulting to ranked here would return zero matches for every real question
   today, since no ranked replays exist yet. Filter only applies when the question names a mode.
5. **Architecture — Option C:** SQL views for the join/aggregation, queried through a fixed,
   parameterized Python function — not exposed to open-ended LLM SQL generation (rejected: the
   existing historical text-to-SQL path has no per-player-identity concept and reintroduces
   correctness risk this project has been steadily removing from the live-player path), and not
   a Python-only query without views either (views make the join reusable/inspectable in `psql`,
   consistent with the user's original idea). This matches the established pattern from v3.5.2's
   `get_coaching_signals()`: deterministic SQL, narrow LLM usage only for phrasing.

## Design

### 1. Schema (`db/schema.sql`)

Two additions — both firsts for this project (no prior `ALTER TABLE` or `CREATE VIEW` exists):

```sql
ALTER TABLE replay_matches ADD COLUMN IF NOT EXISTS blue_score INTEGER;
ALTER TABLE replay_matches ADD COLUMN IF NOT EXISTS orange_score INTEGER;
```

```sql
-- One row per (match_id, username): a per-player summary of one ingested match, joining match
-- metadata with an aggregate over that player's rounds. Backs get_match_history() -- the view
-- does the join/aggregation once; only that function queries it.
CREATE OR REPLACE VIEW replay_match_player_summary AS
SELECT
    m.match_id,
    m.played_at,
    m.map,
    m.mode,
    m.blue_score,
    m.orange_score,
    r.username,
    COUNT(*) AS rounds_played,
    SUM(r.kills) AS kills,
    SUM(r.deaths) AS deaths,
    SUM(r.shots_fired) AS shots_fired,
    SUM(r.shots_hit) AS shots_hit,
    CASE WHEN SUM(r.shots_fired) > 0
         THEN ROUND(SUM(r.shots_hit)::numeric / SUM(r.shots_fired) * 100, 2)
         ELSE NULL END AS shot_accuracy_pct
FROM replay_matches m
JOIN replay_operator_round_stats r ON r.match_id = m.match_id
GROUP BY m.match_id, m.played_at, m.map, m.mode, m.blue_score, m.orange_score, r.username;
```

`_ingest_one_folder()` (`agent/replay_ingest.py`) gains two values in its existing
`INSERT INTO replay_matches` call: `match_meta.get("blue_score")`, `match_meta.get("orange_score")`.

### 2. Router (`agent/router.py`)

New `stat_type`: `"match_history"`. Two new classification fields:

- `"match_count"`: integer or `null`. Extracted only when the question names a number ("last 3
  matches" → `3`). `null` means "all ingested matches for this player."
- `"mode"`: string or `null`. Extracted only when the question names one (e.g. "ranked", "quick
  match" → normalized the same way `season_history`'s playlist values are: `ranked`,
  `quick-match`, etc.). `null` means no mode filter.

Prompt rule distinguishing `match_history` from `season_history`: questions about specific
recent games/matches/sessions ("last N matches", "recent games", "how'd I do last night/this
week") → `match_history`. Questions about seasons or long-run trends ("this season", "over the
seasons", "am I improving") → `season_history` (unchanged). Any named player works, matching
every other `live_player` stat_type.

### 3. Query function (`agent/replay_ingest.py`)

```python
MODE_PATTERNS = {
    "ranked": "%ranked%",
    "quick-match": "%quick%",
    "standard": "%standard%",
    "event": "%event%",
    "arcade": "%arcade%",
    "dual-front": "%dual%",
}
```

`get_match_history(username: str, n: Optional[int], mode: Optional[str]) -> List[dict]`:
parameterized query against `replay_match_player_summary` —
`WHERE username = %s [AND mode ILIKE %s]` (only when `mode` is a known key in `MODE_PATTERNS`;
an unrecognized value is treated as no filter rather than raising) `ORDER BY played_at DESC
[LIMIT %s]` (only when `n` is a positive int). Never raises — matches every other live-data
function's contract; returns `[]` on no matches, same as any other empty-result query.

This mode-pattern mapping is an assumption to revisit once real ranked replay data actually
exists — flagged here the same way `MIN_COACHING_ROUNDS` and friends were flagged as
un-tuned placeholders in the v3.5.2 changelog entry.

### 4. Answer path (`agent/agent.py`)

New `answer_match_history(question, classification) -> dict`, parallel to `answer_live()`/
`answer_evaluation()`, dispatched from `answer()` when `classification["stat_type"] ==
"match_history"` — bypasses `get_live_stats()`/the external r6data API entirely; this data is
100% local Postgres.

- Single-player only for v1 (mirrors `evaluation`'s existing single-player-only scoping). If
  `usernames` has anything other than exactly 1 entry, return
  `{"error": "Match history is only supported for one player at a time."}` rather than guessing.
- New `source: "replay_match_history"` value. `_attach_narration()`'s eligibility check
  (`agent/agent.py`) extends its `source in (...)` tuple to include it, so match-history answers
  get the same coach-voice prose as `sql`/`live` results.
- Zero matches (player never appears in any ingested replay, or a named mode has no matches)
  returns an honest error, same convention as `season_history`'s zero-match handling — never a
  silent empty-looking success.
- `main()`'s CLI printing (`agent/agent.py`) needs no new branch — it already falls through to
  the generic rows-printing path for any source that isn't `"live"` or evaluation's `"scores"`
  shape.

## Row shape

One row per match, per the view: `match_id`, `played_at`, `map`, `mode`, `blue_score`,
`orange_score`, `rounds_played`, `kills`, `deaths`, `shots_fired`, `shots_hit`,
`shot_accuracy_pct`. No `kd_ratio` field in the view itself — computing kills/deaths ratio from
already-present `kills`/`deaths` is left to the narration/explanation step, consistent with how
`season_history` rows carry raw components rather than every derived ratio.

## Out of scope (stated deliberately)

- Per-player win/loss (needs team identity, not confirmed available without further API
  investigation the user chose not to pursue now).
- Backfilling `blue_score`/`orange_score` for the 10 existing matches.
- Comparing two players' match histories in one question (mirrors `evaluation`'s existing
  two-player restriction).
- Operator-level breakdown within a match (e.g. "what did I play each round") — this feature
  answers at the match-summary level; round-by-round detail is a possible future extension of
  the same view/query, not built here.

## Testing

- Unit tests: `get_match_history()` against the real replay tables (matching existing
  `test_replay_ingest.py` patterns — writes to a real local DB, no mocking of the SQL layer)
  covering: no-mode/no-count (all matches for player, DESC by played_at), named count (LIMIT
  applied), named mode (filter applied, matches `MODE_PATTERNS`), unrecognized mode value
  (treated as no filter), zero-match player (empty list, not an error at the query layer —
  `answer_match_history()` is where the empty-result error message lives), `_ingest_one_folder()`
  persists `blue_score`/`orange_score` on a mocked upload response.
- Router tests: `classify_intent()` extracts `match_count`/`mode` correctly, defaults both to
  `null`, and the fallback dict gains both keys — mirroring the pattern from `season_history`'s
  `playlist` field.
- Agent tests: `answer_match_history()` single-player happy path, 2+-usernames error, zero-match
  error, narration attachment.
- Full suite + live smoke eval must stay green; no existing case touches `match_history` today,
  so no re-seeding is expected (new eval cases for this stat_type are a natural follow-up, not
  required to close this spec — the existing historical/live smoke evals don't cover replay
  data at all yet).
