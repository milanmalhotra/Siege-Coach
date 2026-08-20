# ADR-0018: One hosted proxy holds the vendor keys, gated by invite codes

**Status:** Accepted (2026-08-17)

## Context

Siege Coach is being distributed to testers as an installable Windows app (epic #229). Every
question calls Anthropic and Voyage, and every player lookup calls r6data. Those keys cannot
ship inside a desktop binary. The alternatives were bring-your-own keys (each tester creates
three vendor accounts and pays for their own tokens) or real user accounts (email or OAuth,
plus a datastore of people).

## Decision

A single small hosted service, `siege_coach_proxy/`, holds the keys and exposes exactly the
three call shapes the backend makes: `POST /v1/ask-model` (the `ask_model()` kwargs and
return shape), `POST /v1/embed`, and `GET /v1/r6data` (which relays r6data's own status and
body). Access is by invite code: a per-tester code with a daily token cap and a daily r6data
cap, stored in SQLite on the proxy host and administered from a CLI. The backend's three
vendor seams branch to `clients/proxy_client.py` when `PROXY_URL` is set; dev and eval leave
it unset and call vendors directly. The proxy also enforces the shared r6data minute/hour/day
budget (the key is shared by every tester) and a minimum app version (426), and it whitelists
the model names it will forward.

## Consequences

- Testers install and paste a code; no vendor accounts, no billing on their side. Match data
  never leaves their machine (ADR-0010 still holds); only prompts and player-lookup queries
  transit the proxy.
- One hosted component remains, so "installable, no website" is not literally true. It is
  stateless apart from a SQLite file, holds no match data, and runs on a free tier.
- Accepted downside: the operator pays for every tester's tokens, bounded by the per-code caps,
  and a leaked invite code spends that cap until it is revoked. Codes are revocable and usage is
  visible per code per day, which was judged enough for a tester round; real accounts can
  replace codes later without touching the desktop app, since the app only ever sends a header.
- The proxy imports the Anthropic SDK directly. ADR-0003's "single door" applies to the backend
  package; the proxy is a separate deployable whose whole job is to be that door remotely.
