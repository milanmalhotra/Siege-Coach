# Design: Backend Logging (#25)

**Date:** 2026-07-11
**Status:** Shipped in v3.26
**Origin:** architecture review 2026-07-10 (`docs/architecture-review-2026-07-10.md`, §3.2),
last remaining Phase A item after #24 (SQL guardrails, shipped v3.25).

## Problem

The backend has no `logging` usage anywhere (aside from `agent.py`'s unused
`logger = logging.getLogger(__name__)`, added incidentally by the sql-guardrails branch). The
never-raise contract that every live-data/replay function follows is implemented as bare
`except Exception: return None/[]/{}` — currently 21 sites across 6 modules (catalogued below;
the originating issue estimated ~40, actual count on inspection is 21, same shape — note
`get_match_detail`, which the issue's parent architecture review also named, doesn't exist on
`master` yet; it's part of the still-unmerged `match-detail-replay-derivation` branch and is out
of scope here). A real bug (Postgres down, a malformed API response) and an expected/routine
condition (a player who doesn't exist, no cached data) currently produce byte-identical silence.
The only existing diagnostic output anywhere in the backend is one `print()` in
`replay_ingest.sync_replays_with_progress`.

## Goals

- Every swallow point logs what it caught before falling back, distinguishing real failures
  (`logger.exception`, with traceback) from routine/expected conditions (`logger.warning`, no
  traceback).
- One INFO-level summary line per `answer()` call: intent, source, retries, and per-step timing
  — this is also the prerequisite for #34 (merging serial LLM calls), which needs real timing
  data before deciding what to merge.
- Zero behavior change. The never-raise contract, return values, and control flow are
  untouched — this is purely additive. All three eval suites re-run unchanged at the end as the
  proof.

## Non-goals

- No log aggregation, no file output, no structured/JSON logging backend. This is a personal,
  local, single-user project — stderr is the only consumer today.
- No new abstraction (decorator/context-manager) around the swallow-point pattern — see
  "Approach considered and rejected" below.
- No touching the CLI's `print()` calls in `agent.py main()` — those are the CLI's actual
  user-facing output, not diagnostic logging, and are out of scope.

## Approach considered and rejected

**A decorator/helper (e.g. `@log_and_swallow`)** centralizing the try/except-and-log pattern
was considered. Rejected: the fallback return value differs per site (`None` vs `[]` vs `{}`
vs an error dict), so the decorator would need a per-site fallback parameter anyway — no real
duplication removed, and it changes control flow at all 21 sites simultaneously, which is more
risk for a change whose entire point is "no behavior change." Manual instrumentation (below)
touches each site individually, is easy to review one-for-one against the original, and matches
the issue's own framing ("purely additive... evals prove it").

## Design

### 1. Logging setup — `agent/logging_config.py`

One new module:

```python
import logging
import os
import sys

_configured = False

def configure_logging() -> None:
    global _configured
    if _configured:
        return
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stderr,
    )
    _configured = True
```

Called once at the top of `agent.py`'s `main()` (CLI entrypoint) and once at module load in
`server.py` (so it's active whether `server:app` is run via `uvicorn` or imported directly, e.g.
by tests). The `_configured` guard makes a second call a no-op rather than double-registering
handlers, in case both entrypoints ever run in the same process (e.g. a future test that imports
both).

`.env.example` gets one new documented line: `LOG_LEVEL=INFO` (existing `.env` files pick it up
automatically since it's just `os.getenv` with a default — no forced update needed, but it'll be
added there too for consistency with the rest of the project's `.env` files).

Every other module that gains logging keeps the existing per-module pattern already established
in `agent.py`: `logger = logging.getLogger(__name__)` at module level, no shared logger object
passed around.

### 2. Swallow-point instrumentation

All 21 current sites, catalogued by module. Each gets exactly one added line — no control-flow
changes. `logger.exception(...)` is used where the caught exception represents an unexpected
failure (DB down, malformed data, API error); `logger.warning(...)` (no traceback) is used where
the branch represents a routine/expected outcome that already has its own semantically-named
exception type or condition.

**`agent/agent.py`** (6 sites):
| Line | Function | Level | Notes |
|---|---|---|---|
| 203 | `_fetch_operator_roles` | `.exception` | DB query failed |
| 210 | `_run_explanation_model` | `.exception` | `ask_model()` call failed |
| 516 | `shape_live_rows` | `.warning` | model output didn't parse/validate — routine, already falls back safely |
| 544 | `_attach_narration`'s inner call | `.exception` | narration generation failed |
| 753 | `answer()`'s SQL retry loop | `.warning` on non-final attempt (expected — it's about to retry), `.exception` on the final attempt (retries exhausted, this is what actually reaches the user as an error) |
| 790 | `resolve_followup` | `.exception` | `ask_model()` call failed |

**`agent/replay_ingest.py`** (5 sites):
| Line | Function | Level | Notes |
|---|---|---|---|
| 231 | `_ingest_one_folder`'s insert | `.exception` | DB write failed, already rolls back |
| 262 | `_report` callback wrapper | `.warning` | progress callback raised — never a data-integrity issue |
| 302 | `sync_replays_with_progress` (replaces the existing `print`) | `.exception` | top-level ingestion failure |
| 450 | `get_coaching_signals` | `.exception` | DB query failed |
| 511 | `get_match_history` | `.exception` | DB query failed |

**`agent/server.py`** (4 sites):
| Line | Function | Level | Notes |
|---|---|---|---|
| 50 | `/api/ask` | `.exception` | last line of defense — `answer()`'s own never-raise contract means this shouldn't normally fire |
| 82 | `_run_ingestion` | `.exception` | background ingestion thread failed |
| 110 | `/api/setup` (`replay_dir` validation) | `.warning` | routine — bad path is a user input error, not a bug |
| 117 | `/api/setup` (`gamertag` validation) | `.warning` | routine — bad gamertag is a user input error, not a bug |

**`agent/router.py`** (1 site):
| Line | Function | Level | Notes |
|---|---|---|---|
| 135 | `classify_intent` | `.warning` | LLM returned unparseable JSON — routine per the function's own docstring ("a glitch degrades to the existing SQL path"), already has a well-tested fallback |

**`agent/live_stats.py`** (3 sites):
| Line | Function | Level | Notes |
|---|---|---|---|
| 217 | `get_live_stats` (`PlayerNotFoundError`) | `.warning` | routine — player genuinely doesn't exist |
| 220 | `get_live_stats` (`R6DataAPIError`) | `.exception` | real API failure |
| 231 | `get_live_stats` (`R6DataAuthError`) | `.exception` | real auth/config failure |

**`agent/live_client.py`** (2 sites):
| Line | Function | Level | Notes |
|---|---|---|---|
| 61 | `_request` | `.exception` | network failure, re-raised as `R6DataAPIError` — logged before the raise since this is the lowest layer that sees the raw exception |
| 117 | `upload_replay` | `.exception` | same pattern for the replay-upload request |

Each log call includes the relevant identifying context as format args (never raw f-string
interpolation into the message, so `logging`'s lazy formatting is preserved) — e.g. operator
names, username, match/folder identifiers, SQL error text — whatever is already in scope at
that point, no new plumbing needed to fetch it.

### 3. Per-`answer()` summary line

`answer()` (`agent/agent.py`) is the single choke point both the CLI and `/api/ask` call
through. Wrap it with `time.monotonic()` measurements around each phase (classification, the
source-specific branch, narration) and log one INFO line right before each `return`:

```
answer question="..." intent=live_player stat_type=evaluation source=live retries=0 classify_ms=180 fetch_ms=310 narrate_ms=420 total_ms=910 error=None
```

- `question` truncated to ~80 chars.
- Fields present depend on the path actually taken — `out_of_scope` logs almost nothing beyond
  `intent`/`total_ms` since it returns immediately after classification; the `sql` path logs
  `retries` meaningfully; live/replay paths log their fetch step.
- This single log line is the concrete deliverable #34 needs (measured serial-call latency)
  before deciding what to merge.

### 4. Testing

New `tests/test_logging.py` using pytest's `caplog` fixture:
- One test per module (not per site — 6 tests, not 21) that forces a representative swallow
  point in that module to trip and asserts a log record landed at the expected level
  (`ERROR` for `.exception()` calls — `caplog` reports these at `ERROR` level regardless of the
  logger call name, since `.exception()` is `.error()` + traceback — `WARNING` for the routine
  sites) containing identifying context (e.g. the operator name, the username).
- One test asserting `answer()` emits exactly one INFO summary line per call, checked for two
  different `source` values (`sql` and `out_of_scope` — the two reachable without mocking the
  live API), confirming the expected fields are present.
- No test added for every individual site — the existing behavior tests (asserting the fallback
  return value on failure) already prove the never-raise contract and are untouched; these new
  tests only prove logging fires alongside the existing behavior.

All three eval suites (`eval/run_eval.py`, `eval/run_live_smoke.py`, `eval/run_api_eval.py`)
get a full re-run at the end, unchanged scores expected (49/49, 33/33, 7/7) — the standard
proof-of-no-regression for this project.

## Files touched

- New: `agent/logging_config.py`, `tests/test_logging.py`
- Modified: `agent/agent.py`, `agent/replay_ingest.py`, `agent/server.py`, `agent/router.py`,
  `agent/live_stats.py`, `agent/live_client.py`, `.env.example`
- CHANGELOG.md entry on completion (version number TBD at merge time, next after v3.25).
