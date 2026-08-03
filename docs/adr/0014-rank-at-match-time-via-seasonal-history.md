# ADR-0014: Rank-at-match-time via r6data's seasonalStats history, resolved post-ingestion

**Status:** Accepted (2026-08-03)

## Context

The match scoreboard showed each player's *current* rank, not their rank when the match was
actually played. Rank drifts every match, so this was actively misleading for anything but a
player's single most recent match.

Design research (2026-08-03) established that rank/RP is not present in the `.rec` replay file
at all -- it's server-side Ubisoft matchmaking state, not local client telemetry -- and that
calling Ubisoft's own API directly is both practically broken (DataDome-protected, the
established open-source wrapper abandoned after an April 2026 auth change) and prohibited by
Ubisoft's ToS regardless. r6data.com's `type=seasonalStats` endpoint is the only viable source:
a genuine per-snapshot RP ledger (`data.history.data`, timestamp + rank/points/color per entry),
requiring only the API key this project already holds. Its window is rolling and shallow --
observed ~13-14 days deep, not a permanent archive.

## Decision

- Store rank-at-match-time on a new table, `replay_player_ranks`, one immutable row per
  (match, player) -- not a column on the existing per-round `replay_operator_round_stats`
  (wrong grain: it would duplicate the same value across every round) and not a mutable column
  on a player table (rank is a fact about a specific match, not a current player attribute).
  Once `rank_resolved_at` is set, the row is never overwritten by a later pass.
- Resolution picks the earliest history snapshot at or after the match's `played_at` -- never
  the closest snapshot *before* it, and never a fallback guess when nothing qualifies. A match
  outside the ~14-day window resolves to nothing, by design, not as an error. This means the
  stored value is the rank the player ended up at once the match's result was already applied --
  the *post-match* rank, not the rank they carried into the match. That is deliberate (a
  same-or-later snapshot is the closest verifiable data point r6data offers), not an oversight;
  a future reader should not assume this column holds the pre-match rank.
- The new r6data endpoint is wired through `live_stats.py`'s *existing* cache/budget pipeline
  (a new `"rank_history"` stat_type) rather than a new ad hoc call path. This is the first
  feature where r6data traffic originates from the ingestion pipeline instead of only from an
  on-demand live-query agent -- and it now competes for the same shared rate-limit budget
  (`live_budget.py`: 40/min, 400/hr, 2500/day) as every live player-stat lookup. Routing through
  `live_stats.get_live_stats()` means it inherits the 24h cache for free, which is also the
  mechanism that satisfies "fetch each unique player's history once per ingestion session"
  without any new caching code.
- Enrichment is a decoupled step, its own DB transaction, run after
  `sync_replays_with_progress()`'s ingestion loop -- never inside `_ingest_one_folder()`'s
  transaction. A failed or slow r6data call must never block or fail core replay parsing.
- One function, `enrich_ranks()`, serves both "just-ingested" and "backfill/retry" -- both real
  call sites invoke it with no arguments. `find_unresolved_candidates()`'s query naturally
  covers all three cases (never attempted, prior NULL attempt, pre-feature backlog) with a
  single `LEFT JOIN ... WHERE rank_resolved_at IS NOT NULL` anti-join, bounded to the same
  14-day window. There is no scheduler in this codebase (confirmed: none exists anywhere) --
  enrichment runs opportunistically on every app launch that has replay folders to scan, plus
  on demand via `scripts/backfill_replay_ranks.py`, following this repo's existing
  re-runnable-backfill-script convention rather than introducing a new job-scheduling system.
- Platform defaults to `"uplay"` (`live_stats.DEFAULT_LIVE_PLATFORM`) for every player, since no
  per-player platform or account-linking data exists anywhere in this codebase today.

## Consequences

- Accepted downside: players on psn/xbl/steam will never resolve until a future account-linking
  feature exists to supply their real platform -- they'll simply accumulate as permanently
  `unresolved` rows, indistinguishable from a transient r6data failure. Not solved here.
- Accepted downside: matches older than r6data's rolling history window (~2 weeks) can never be
  backfilled, including matches ingested before this feature shipped if they're already outside
  that window by the time `scripts/backfill_replay_ranks.py` first runs. This is a hard ceiling
  on backfill depth, not a bug.
- Accepted cost: enriching all 10 players per match (not just the account holder) multiplies
  r6data quota usage against the same shared budget every other live-data feature draws from.
  Batching by unique player per sweep (via the existing cache) is the mitigation; if quota
  becomes binding in practice, revisiting "all players" scope is the first lever, not a bigger
  plan tier. Issues #185 (negative-caching backoff) and #186 (per-sweep call cap) landed shortly
  after this ADR to bound this cost in practice, rather than leaving it fully open-ended.
- `r6data_client.py`'s single-caller invariant (`data/live_stats.py` only) is preserved --
  `rank_enrichment.py` never imports it directly.
