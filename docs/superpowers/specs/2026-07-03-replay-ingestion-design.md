# Match Replay Ingestion — On-Demand Local Scan Design (Phase 3.5.5)

**Status:** Approved for implementation planning
**Context:** Phase 3.5.5 ("match replay ingestion pipeline") was captured as an idea but never
brainstormed (`siege-coach-plan.md`), and was tightly coupled to two other undecided items: 3.5.2
(live-data retrieval architecture) and 3.5.3 (chat UI, blocked on a web-vs-installed-app
decision) — because the originally-assumed design was an always-running installed app with a
background folder-watcher, which would have forced resolving 3.5.3's tech-stack question first.
This spec resolves 3.5.5's core feasibility question on its own, and in doing so removes the
forced dependency on 3.5.3 entirely.

Two real findings from re-grounding this in actual data (the plan doc's numbers were estimates,
not measurements) reshaped the design during this brainstorm:
1. **A single real 3-round match's raw replay response is 11.4MB** (~3.8MB/round), not the
   "~250KB-per-round" the plan doc estimated — over 10x heavier. Keeping raw responses
   indefinitely was never viable at this size.
2. **r6data's free-tier replay storage limit is 10** (the official docs' example response body
   showed `"limit": 20`, but a real upload against this account's actual key returned
   `{"plan": "free", "limit": 10, "used": 2, "remaining": 8}` — confirmed empirically during
   Task 2's implementation, not assumed from the docs' example). The docs only document two
   endpoints — upload and retrieve-by-ID (both under the bare `r6data.com` domain, not
   `api.r6data.com` used by the stats API — also confirmed empirically after two failed guesses).
   No list-stored-replays or delete-replay endpoint exists in the documentation, and behavior at
   the cap (auto-evict vs. hard reject) is undocumented. This is designed around defensively
   (treat 10 as a hard, unmanageable ceiling) rather than assumed away.

## Why this isn't just "add a background watcher"

1. **On-demand-scan-on-CLI-launch reuses the execution model Siege Coach already has**, rather
   than requiring new always-on infrastructure (a service/daemon/tray app, auto-start-on-boot,
   "keep it running reliably" engineering). Since matches only need to be ingested once ever, a
   quick local-file scan on every launch is cheap in the common case (zero new files most of the
   time) and only does real work right after a new match was actually played. This is what
   removes the forced dependency on 3.5.3's web-vs-installed-app decision — as long as any future
   UI still runs locally (which it needs to anyway, for DB access), this ingestion step works
   underneath it unchanged.
2. **"Derive and discard" is the only storage approach that doesn't hit a wall almost
   immediately**, given the real 11.4MB/match size and the tightly-capped, likely-unmanageable
   10-replay storage quota. Computing the specific metrics that matter and persisting only those
   (in relational tables, the same pattern this project already uses for the historical
   `round_performance` table) keeps storage small and predictable indefinitely, at the cost of
   permanently losing anything not captured at ingestion time for a given match.

## In scope for this pass

- A pre-flight replay scan that runs at the start of every CLI invocation, before the user's
  question is answered.
- Content-hash-based tracking of which `.rec` files have already been ingested (matchID isn't
  derivable from the file until after upload/parse, so tracking must key off file identity).
- Three new relational tables capturing exactly the metrics the project's stated end-goal named:
  shot accuracy, engagement win/loss by first-shot-advantage, and per-operator/per-map
  aggregation (via joins across these tables).
- Derive-and-discard: the raw parsed JSON response is never persisted past the derivation step.
- Graceful, never-block-the-user error handling for missing configuration, upload/parse
  failures, and (once its real shape is known) quota exhaustion.

## Explicitly out of scope

- Any background/always-running watcher process — ruled out in favor of the on-demand model
  above.
- Storing raw replay JSON (e.g. in a `jsonb` column) — ruled out; see the size/quota findings
  above.
- Auto-detecting the `MatchReplay` folder location across different Steam/Ubisoft Connect
  install configurations — too fragile across setups; requires one explicit `.env` value
  instead.
- Designing retry-suppression logic for r6data's quota-exceeded error — its exact shape is
  undocumented; this needs to be observed empirically (the same way this project previously
  discovered "player not found" returns an HTTP 500 with a string-encoded nested error, not a
  clean 404) before it can be handled specifically, rather than guessed at now.
- A deeper Ubisoft ToS legal review beyond the brief check already noted in the plan doc.
- Designing 3.5.2 (retrieval architecture for this new data) or 3.5.3 (chat UI) themselves — this
  spec only removes the forced dependency between them and 3.5.5; it doesn't design either.

## Architecture

### 1. Configuration

New `.env` variable `R6_REPLAY_DIR`, pointing to the local `MatchReplay` folder (location
confirmed in earlier research: inside the Steam/Ubisoft Connect install directory, not
`Documents\My Games`). If unset, the ingestion step is skipped silently (logged once per run,
not on every launch) — replay ingestion is an optional enhancement layered on top of Siege
Coach, not a requirement to use it at all.

### 2. New module: `agent/replay_ingest.py`

Follows this project's existing module-per-concern pattern (mirrors how `live_client.py` /
`live_budget.py` / `live_stats.py` split raw transport, budget tracking, and orchestration into
separate files):

- `scan_for_new_replays(replay_dir: Path) -> List[Path]` — lists `.rec` files in the directory,
  computes a content hash for each, and filters out any hash already present in the
  `ingested_replays` table.
- `ingest_replay(path: Path) -> dict` — uploads the file to r6data's replay endpoint
  (`POST /api/replays/api/upload`). On success: derives metrics (below), persists them, and
  records the file's hash in `ingested_replays`. On any failure (network, non-2xx response,
  unparseable content): logs the failure and leaves the hash unrecorded, so it's retried on a
  future launch — never raises, matching every other live-data function in this codebase.
- `derive_operator_round_stats(round_data: dict) -> List[dict]` — for each player in a round,
  computes `shots_fired` (`len(shots[])` for that player), `shots_hit` (count of `hits[]` where
  that player is the shooter), and `shot_accuracy_pct`.
- `derive_engagements(round_data: dict) -> List[dict]` — for each `hits[]` entry marked
  `isKill: true`, finds both the shooter's and victim's `shots[]` entries in the time window
  immediately before the kill and compares timestamps to determine `first_shooter`. Labeled and
  documented as a derived heuristic, not a value r6data provides directly — this hasn't been
  validated against more than the one saved fixture match yet (see Open Items).

### 3. New Postgres tables

- **`ingested_replays`**: `file_hash` (PK), `ingested_at`, `match_id` (nullable until known),
  `status` (`"success"` | `"failed"`).
- **`replay_matches`**: `match_id` (PK), `played_at`, `map`, `mode`, `rounds_count`,
  `ingested_at`.
- **`replay_operator_round_stats`**: `match_id` (FK), `round_number`, `username`, `operator`,
  `side`, `shots_fired`, `shots_hit`, `shot_accuracy_pct`, `kills`, `deaths`.
- **`replay_engagements`**: `match_id` (FK), `round_number`, `player_a`, `player_b`,
  `first_shooter`, `winner`, `outcome`.

Metrics are derived and stored for **every player in the match**, not just the local user's own
account — the raw response already covers all players, so this is free additional value, and it
means future questions like "what's my shot accuracy on Ace" resolve through the same
username-based identity flow the rest of the app already uses, with no special-casing for "which
account is the local machine's owner."

### 4. Wiring into `agent/agent.py`

`main()` gains a call to a new `sync_replays()` function (from `replay_ingest.py`) immediately
before `answer()` is called, wrapped in its own `try/except` so any unexpected failure in the
entire replay pipeline can never prevent the user's actual question from being answered —
mirrors `_fetch_operator_roles()`'s existing defensive-swallow pattern in `agent.py`.

## Error handling

- `R6_REPLAY_DIR` unset or missing: skip ingestion, log once, proceed normally.
- Upload/network/parse failure for a given file: logged, left unmarked in `ingested_replays`,
  retried on a future launch, question-answering unaffected.
- Quota exhaustion (once its real error shape is known): same graceful-skip behavior initially;
  a "stop auto-retrying quota-specific failures" refinement is a deliberate fast-follow once the
  real error format is observed, not designed blind now.
- A file that uploads successfully but fails to parse into the expected shape (corrupted/partial
  `.rec`): recorded as `status: "failed"` in `ingested_replays`, not fatal.

## Testing

- Unit tests for `derive_operator_round_stats()` and `derive_engagements()` against the real
  saved `_replay_response.json` fixture, with hand-verified exact expected values — same
  fixture-based, exact-value pattern already used throughout the Impact Score feature's tests,
  not mocks.
- Unit tests for hash-based ingestion tracking: a new file gets ingested; an already-ingested
  hash is skipped; a failed ingestion is not marked and is retried.
- A test for the pre-flight scan step itself using a temp directory with fake `.rec` files and a
  mocked upload call, covering the skip/ingest/failure branches without hitting the real API.
- No changes needed to the existing historical or live-player eval suites — this feature is
  fully additive and doesn't touch either existing code path.

## Open items to verify during implementation

- r6data's real quota-exceeded error shape and status code (undocumented; needs an empirical
  check, ideally without spending meaningful real quota to discover it).
- Whether r6data auto-evicts the oldest stored replay at the 10-slot cap or hard-rejects new
  uploads — still unknown; the design treats 10 as a hard ceiling either way, so this only
  affects how much of a ceiling it actually turns out to be in practice.
- Exact behavior for a corrupted or partial `.rec` file upload (does r6data reject it cleanly, or
  return a malformed/partial parse?).
- Whether shot-timestamp-based `first_shooter` detection produces sensible, trustworthy results
  across a variety of real engagements — only validated by eye against the one saved fixture
  match so far, not yet checked against a broader sample.
