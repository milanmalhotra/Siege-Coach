# ADR-0009: Stateless backend — the frontend owns conversation state

**Status:** Accepted (retroactive — decided with the chat UI (Phase 3.5.3a), documented 2026-07-24)

## Context

The chat UI introduced multi-turn conversations, which need history for follow-up
questions ("what about on defense?"). The server could hold sessions (in memory or in
Postgres), or the client could resend the conversation each turn. The tool is
single-user and local; there is no auth and no multi-tenant concern yet.

## Decision

The FastAPI server keeps **no** conversation state. The browser stores the running
conversation and sends the full history — as `{question, answer}` pairs, where
`answer` is the rendered prose string — with every `/api/ask` request. Server-side,
`resolve_followup()` collapses history + new question into one standalone question, so
everything downstream of it is history-free. The single deliberate exception to
statelessness is the lock-guarded in-memory ingest-progress dict behind
`/api/ingest-status`.

## Consequences

- No session store, no expiry logic, no cross-request bugs; a server restart loses
  nothing but an in-flight ingest's progress display.
- The standalone-question rewrite means the SQL generator, router, and agents never
  need conversation context — one seam handles all of multi-turn.
- History carries the *prose* answers only, so follow-up resolution can only build on
  facts that made it into a chat bubble — a real, accepted limitation.
- Request payloads grow with conversation length (fine locally); a future
  multi-tenant version (the deferred Phase 3.5.3b) would revisit this together with
  auth.
