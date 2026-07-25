# ADR-0003: `ask_model()` is the single door to the LLM

**Status:** Accepted (retroactive — decided at project start, hardened in v3.24, documented 2026-07-24)

## Context

The pipeline makes LLM calls from six different sites (follow-up resolution, intent
classification, SQL generation, live-row selection, narration, evaluation/match
explanations). Scattering `anthropic.Anthropic(...)` construction across them would
mean six places to change models, tune retries/timeouts, or add token accounting —
and six places for those concerns to silently diverge.

## Decision

Every LLM call in the codebase goes through one function:
`clients/anthropic_client.ask_model()`. No other module imports the Anthropic SDK.
Retry/backoff and timeout policy live in that one file (v3.24 hardening). The same
single-door pattern is applied to the other external systems: `r6data_client.py` for
the live-stats API, `rec_parser_client.py` for the replay parser.

## Consequences

- Swapping models, adjusting temperature defaults, or adding call accounting is a
  one-file change with six beneficiaries.
- Call sites stay about *what* to ask, not *how* to call — prompts and validation
  logic are the only thing that varies per site.
- The seam is exactly where you'd mock for tests, and exactly where per-call logging
  lands.
- Trade-off accepted: per-call knobs must be threaded through `ask_model()`'s
  signature (e.g. `temperature`, `system`) rather than set ad hoc — a mild ceremony
  that has so far stayed small.
