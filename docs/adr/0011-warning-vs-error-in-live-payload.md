# ADR-0011: `warning` vs `error` in the live-data answer payload

**Status:** Accepted (2026-07-27)

## Context

`get_live_stats()` and `answer_live()` sometimes have real data to return (a stale
cached result, or one player's data in a two-player comparison) even though something
also went wrong (the rate-limit budget is exhausted, a live r6data call failed, or one
comparison player's fetch errored). Before this change, that partial success was
encoded as a non-null `error` string alongside non-empty `rows` — but every consumer
(`chatLogic.js`'s `renderAnswer()`, `vizspec.js`'s `answerToVizSpec()`, `cli.py`)
treated any non-null `error` as fatal and discarded the rows outright (issue #114).
The exact scenario the stale-cache fallback exists for showed the user an error
message and nothing else.

## Decision

Split the single overloaded `error` field into two: `error` (`str | None`) means no
usable data exists at all; `warning` (`str | None`) means data is present despite a
recoverable issue. The two are mutually exclusive whenever `rows` is non-empty —
`error` is always `None` in that case. `get_live_stats()`, `answer_live()`, and
`answer_evaluation()` all follow this; `warning` is present (possibly `None`) on every
dict those functions return. Consumers check `error` to decide whether to render
anything at all, and `warning` to show an additional non-blocking note alongside real
data.

## Consequences

- Callers that only ever checked `error` before this change will silently miss a
  `warning` unless updated to read it — the field is additive, not a breaking rename,
  so old code doesn't break, it just under-informs the user in the stale-serve case.
- `answer_match_history()` and `answer_coaching_signal()` still use the single-`error`
  convention from ADR-0005 and don't set this key at all — a future extension of
  `warning` to those paths is a straightforward follow-up, not a contract change.
- `docs/api-contract.md` documents the field's presence/absence per `source` variant,
  same as every other envelope field.
