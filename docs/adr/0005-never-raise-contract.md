# ADR-0005: Never-raise contract at every data boundary

**Status:** Accepted (retroactive — established with the first live-data path, documented 2026-07-24)

## Context

The answer pipeline crosses several failure-prone boundaries: the r6data API (network,
quota, unknown gamertags), Postgres, the replay parser, and every LLM call. If any of
these raised freely, each caller up the stack would need its own try/except judgment,
and a transient failure in a garnish step (like narration) could take down an
otherwise-good answer.

## Decision

Every function at a data boundary — `answer_live()`, `answer_evaluation()`,
`answer_match_history()`, `answer_coaching_signal()`, `get_live_stats()`,
`get_match_history()`, `get_coaching_signals()`, `narrate_rows()`,
`resolve_followup()`, and kin — documents and honors a **never-raise contract**: every
failure mode folds into an empty result, a fallback value, or an `{"error": ...}` dict.
Errors travel as data, not exceptions. On the wire this means domain failures arrive
inside a `200` body (see api-contract.md); a non-2xx response signals a contract
breach, not a domain error.

## Consequences

- The orchestrator (`dispatch.answer()`) composes agents without defensive wrapping
  around their calls — each agent function is trusted to honor its own never-raise
  contract. `dispatch.answer()`'s own direct LLM calls (SQL generation and retry
  regeneration) are the one exception: they're wrapped locally (`_generate_sql()`,
  added for issue #115) since they aren't delegated to an agent function that already
  promises never-raise. The delivery layer (`cli.py`/`server.py`) still needs exactly
  one catch-all for breaches.
- Best-effort steps degrade gracefully by construction: narration failure yields
  `None` and the UI falls back to rows; a classification glitch falls back to the
  well-tested SQL path.
- Failure behavior is *documented per function* in its docstring, and unit tests
  assert it — the contract is testable.
- Trade-off accepted: errors-as-data means callers must *check* rather than being
  forced by the type system; a forgotten check shows a blank answer instead of a
  stack trace. The eval suites and the one INFO summary log line per answer are the
  safety net.
