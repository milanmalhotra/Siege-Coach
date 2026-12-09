# siege_coach_backend — package context

The FastAPI + CLI backend. Read the root `CLAUDE.md` first for project-wide rules.

## Three contracts you must not break

These are invisible from any single file and easy to violate by accident.

1. **Never raise.** Every live-data function folds every failure mode into an empty result or
   an `{"error": ...}` dict — it never propagates an exception to its caller. Applies to
   `answer_live`, `answer_evaluation`, `answer_match_history`, `answer_coaching_signal`,
   `get_live_stats`, `get_match_history`, `get_coaching_signals`.
   Rationale: `docs/adr/0005-never-raise-contract.md`.

2. **All LLM calls go through `ask_model()`** in `clients/anthropic_client.py`. Never call the
   Anthropic SDK directly from anywhere else.
   Rationale: `docs/adr/0003-single-door-llm-wrapper.md`.

3. **The LLM phrases; it never computes.** It classifies intent, shapes and selects rows, and
   writes narration. It never computes a score or writes ad-hoc SQL against replay data —
   those are deterministic Python or SQL views.
   Rationale: `docs/adr/0004-llm-for-language-not-computation.md`.

## Request flow

`resolve_followup()` runs in the **delivery layer, not in `answer()`**. `server.py` calls it
before `answer()`, to rewrite a conversational follow-up into a standalone question. It is
skipped with zero LLM calls on a conversation's first turn, and the CLI skips it entirely
(single-turn). Everything downstream is identical for both entrypoints.

`answer()` in `dispatch.py` then orchestrates:

`classify_intent()` → an agent → narration (via `_attach_narration()` → `narrate_rows()`)

`classify_intent()` lives in `router.py` and returns one of three intents:

| intent | goes to | notes |
|---|---|---|
| `historical` | `agents/sql.py` | RAG schema chunks → generated SQL → Postgres, retry loop on failure |
| `live_player` | dispatches on `stat_type`, below | |
| `out_of_scope` | fixed refusal string | no further LLM call |

The `live_player` sub-dispatch, in the order `dispatch.py` checks it:

| stat_type | agent | data source |
|---|---|---|
| `evaluation` | `agents/evaluation_flow.py` | deterministic Impact Score + narrow LLM explanation |
| `weakest_map`, `first_shooter_win_rate`, `positioning_approach`, `accuracy_trend`, `recoil_control` | `agents/coaching_signal.py` | 100% local Postgres |
| `match_history` | `agents/match_detail.py` | 100% local Postgres, never the r6data API |
| anything else | `agents/live.py` | r6data API + cache, LLM row selection |

The `match_history` and coaching-signal rows come from locally-parsed `.rec` replays via
`clients/rec_parser_client.py` (the sibling r6-rec-parser project, ADR-0010) — never the r6data
API. That dependency is commented out in `requirements.txt` by default, so on a clean checkout
these paths return empty until it's installed.

`narrate_rows()` (`agents/narration.py`) additively attaches 1-3 sentences of coach-voice prose
to rows-type answers. It is best-effort and never blocks the underlying answer if it fails.

## Layering

| dir | responsibility |
|---|---|
| `agents/` | one file per answer path; each owns its prompt and result shape |
| `clients/` | outbound HTTP/SDK wrappers — `anthropic_client`, `r6data_client`, `rec_parser_client` |
| `data/` | Postgres access + normalization — `connection`, `schema_context`, `live_stats`, `live_budget`, `replay_ingest` |
| `domain/` | pure business logic, no I/O — `impact_score` |
| `config/` | one-time process setup — `logging_config` |

## Running it

- Server: `venv/Scripts/python -m uvicorn siege_coach_backend.server:app --reload --port 8000`
  from the repo root, or `scripts/dev-backend.ps1`.
- CLI: `venv/Scripts/python -m siege_coach_backend.cli "your question"`

## Detail lives in docs/

`docs/architecture.md` (request flow + sequence diagrams) · `docs/modules.md` (per-module
responsibilities) · `docs/api-contract.md` (endpoints and every answer-payload variant).

Change any of those behaviors and update the doc in the same commit.
