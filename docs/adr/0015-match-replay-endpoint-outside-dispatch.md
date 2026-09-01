# ADR-0015: Match replay data bypasses the NL dispatch pipeline

**Status:** Accepted, sampling model superseded in part by ADR-0022 (2026-08-04)

## Context

Every existing answer in this codebase flows through `dispatch.answer()`: a natural-language
question in, `classify_intent()` → an agent → optional narration, JSON out. The match replay
viewer (round-by-round player positions/facing on a 2D map) is triggered by clicking a button in
an already-rendered answer, identified by `match_id` and `round_number` — there is no question
to classify, and the data (already-stored `raw_response` position/yaw traces) needs no LLM
involvement at all.

## Decision

Add a standalone `GET /api/replay/{match_id}/{round_number}` endpoint that calls
`get_match_replay()` (`data/replay_positions.py`) directly, entirely outside `dispatch.answer()`.
The frontend fetches it lazily (once per round, on demand) from a UI-only state (`VizPanel`'s
`openReplay`), never through the chat's question/answer flow.

> Superseded in part by ADR-0022, 2026-08-31: the sampling model described below no longer
> holds. `domain/position_resampling.py` has been deleted and frames are no longer resampled
> onto a fixed 20 Hz timeline. The rest of this decision, that replay data bypasses the natural
> language dispatch pipeline, still stands. The original text is kept as the dated record.

`get_match_replay()` reads the same `raw_response` JSON `data/replay_ingest.py` already stores
per match — no new ingestion path. It resamples the sparse, independently-timed position and
yaw traces onto one shared fixed-rate (20 Hz) timeline via pure functions in the new
`domain/position_resampling.py`, mirroring `domain/impact_score.py`'s existing pattern of
DB/API/LLM-free, unit-testable domain logic.

## Consequences

- Adds a second interaction shape to the frontend↔backend contract: most of the UI talks to the
  backend by asking a question through `/api/ask`; this one talks to it by ID through a REST
  path. A future contributor reading `api-contract.md` needs to understand both shapes, not one.
- Kept `dispatch.answer()`'s existing "one LLM-classified question in, one JSON answer out"
  contract completely unchanged — no new intent, no new `stat_type`, no risk to
  `classify_intent()`'s existing accuracy.
- The endpoint still follows the never-raise contract (ADR-0005) even though it sits outside
  `dispatch.py` — that contract is repo-wide, not pipeline-specific.
