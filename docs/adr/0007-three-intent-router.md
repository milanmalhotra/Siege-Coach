# ADR-0007: A three-intent classifier routes every question

**Status:** Accepted (retroactive — introduced with the live-player path, documented 2026-07-24)

## Context

Once live player stats joined the historical dataset, one prompt could no longer serve
every question — the data sources, prompts, and safety properties differ completely.
Alternatives considered implicitly: one mega-prompt with tools/branches inside it, LLM
tool-choice (hand the model function definitions and let it pick), or an explicit
classify-then-dispatch step.

## Decision

`router.classify_intent()` makes one LLM call that returns a small JSON object:
`intent` (`historical` / `live_player` / `out_of_scope`) plus seven extracted fields
(usernames, platform, stat_type, operator, playlist, match_count, mode). Plain Python
in `dispatch.answer()` then routes on that dict — including the `stat_type` fan-out to
the five live/replay agents. Parse failures fall back to `historical`; a deterministic
regex backfills playlist names the model drops.

## Consequences

- Routing is inspectable and loggable: every answer's summary line records exactly
  which intent/stat_type fired, so misroutes are diagnosable from logs (this is how
  the v3.36 coaching-signal misrouting was pinned down and fixed).
- Each agent keeps a small, focused prompt (or none at all); adding a new answer type
  means a new `stat_type` value and an agent, not a bigger mega-prompt.
- The classifier prompt *is* a growing rulebook — every routing subtlety lands there
  (flagged as a scaling concern in the 2026-07-10 review, §4.1). Accepted while eval
  scores hold at 100%.
- One extra LLM call of latency on every question — the price of explicit routing.
