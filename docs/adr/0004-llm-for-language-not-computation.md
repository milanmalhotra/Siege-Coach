# ADR-0004: The LLM handles language; deterministic code handles computation

**Status:** Accepted (retroactive — established with the Impact Score work (v3.11) and re-confirmed on every live-data feature since, documented 2026-07-24)

## Context

Once live player stats and replay data entered the picture, each new feature faced the
same fork: let the LLM compute the answer (flexible, zero marginal code, unauditable
and non-reproducible), or compute deterministically and use the LLM only to communicate
(more code per feature, but testable and always the same number for the same input).
A coaching tool that tells a player their gunfight win rate cannot hallucinate it.

## Decision

The LLM is confined to language tasks: classifying intent, rewriting follow-ups,
*selecting* already-fetched rows, and phrasing prose. Every real computation is
deterministic code: Impact Score (`domain/impact_score.py`, pure functions), coaching
signals and match aggregation (SQL in `replay_ingest.py`), rate budgeting, caching.
The LLM never writes SQL against replay or live data — the one LLM-SQL path
(ADR-0006) is scoped to the read-only historical dataset. Where the LLM's output *is*
trusted, it's validated first: shaped rows are checked against the input set,
classifications fall back to `historical` on parse failure, narration falls back to
`None`.

## Consequences

- Numbers shown to the player are reproducible, unit-testable, and never invented.
  The eval suites can assert exact values.
- LLM failures degrade to blander output (raw rows instead of narration, the SQL path
  instead of a live route) — never to wrong numbers.
- Each new live/replay feature costs real backend code (a scoring function, a SQL
  view) instead of a prompt. That's the accepted price; it's also why features like
  coaching signals shipped with deterministic contracts the UI can rely on.
- The pattern gives every LLM call site a natural shape: prompt → validate → fall
  back. New call sites are expected to follow it.
