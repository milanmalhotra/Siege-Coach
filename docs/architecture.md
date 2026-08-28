# Siege Coach — Architecture

Source of truth: the code (`siege_coach_backend/`, `siege_coach_frontend/`). This doc is
documentation, not generated — if you change the request flow, an agent's contract, or an
LLM call site, update this file in the same commit.

Companion docs: [`api-contract.md`](api-contract.md) (exact wire shapes),
[`modules.md`](modules.md) (per-module responsibilities), [`schema.md`](schema.md)
(database ER diagrams), [`adr/`](adr/README.md) (why things are the way they are).

---

## 1. System context

Two entry points (React chat UI, CLI) converge on one orchestrator, `dispatch.answer()`,
which talks to exactly four external things: Postgres, the Anthropic API, the r6data API,
and the local `.rec` replay parser.

```mermaid
flowchart LR
    subgraph entry ["Entry points"]
        UI["React chat UI<br/>(siege_coach_frontend, Vite dev server :5173)"]
        CLI["CLI<br/>python -m siege_coach_backend.cli"]
    end

    subgraph server ["FastAPI server :8000 (server.py)"]
        ASK["POST /api/ask"]
        SETUP["POST /api/setup"]
        STATUS["GET /api/ingest-status"]
    end

    DISP["dispatch.answer()<br/>(the orchestrator)"]
    INGEST["replay_ingest<br/>(background thread)"]

    PG[("Postgres<br/>(incl. schema_embeddings)")]
    ANTH["Anthropic API<br/>(via ask_model, the single door)"]
    R6D["r6data API<br/>(live player stats)"]
    REC["r6-rec-parser<br/>(local .rec replay files)"]

    UI --> ASK
    UI --> SETUP
    UI --> STATUS
    ASK --> DISP
    SETUP --> INGEST
    CLI --> DISP
    CLI -->|"sync_replays() on startup"| INGEST

    DISP --> PG
    DISP --> ANTH
    DISP --> R6D
    INGEST --> REC
    INGEST --> PG
```

Key properties visible at this level:

- **The server is stateless per request.** The browser owns the running conversation and
  resends it every turn (`history` in the `/api/ask` body). The only server-side mutable
  state is a single in-memory ingest-progress dict behind a lock, polled via
  `/api/ingest-status`.
- **All LLM traffic goes through one function** — `ask_model()` in
  `clients/anthropic_client.py`. No other module constructs an Anthropic client.
- **The CLI and the server share the exact same pipeline.** `server.py` adds
  `resolve_followup()` (the CLI is single-turn and skips it) and a `default_username`
  backfill from the signed-in gamertag; everything downstream is identical.
- **`INGEST` triggers a decoupled rank-enrichment pass after each sync.** Once a sync's
  ingestion loop closes its connection, `replay_ingest` calls `rank_enrichment.enrich_ranks()`
  in its own try/except (an r6data outage can never affect already-committed match ingestion)
  to resolve each match participant's rank at match time, drawing from the same rate-limit
  budget as live queries (`data/live_budget.py`).
- **`GET /api/replay/{match_id}/{round_number}` sits outside this diagram's `DISP` path
  entirely.** It's a direct UI-triggered fetch by `match_id`/`round_number` from the match
  replay viewer's "View Match Replay" button, not a natural-language question, so it never
  touches `dispatch.answer()`'s classify → agent → narrate pipeline (ADR-0015). Alongside the
  position frames it now carries per-bullet shot rays and the round's engagements, each with
  deterministic facts (who saw whom first, who fired first, reaction time, shots, distance)
  from `domain/engagement_facts.py`, whose sight cone converts the parser's yaw to a bearing
  first (the parser's yaw is a quarter turn from math convention). Those facts are computed at
  request time from the stored parser JSON, never at ingest, so changing the viewer or the facts
  never needs a re-derive.
  Clip mode renders a first-person panel beside the map from those same frames and shot rays:
  angular size from ground distance, a 90 degree field of view, and a level (true-horizon)
  camera; each target's box is placed by the real pitch to their feet and head from the height
  difference, dimmed past one floor's height gap and dropped when a shot's `range_m` shows a
  wall or floor cut it off first. It is rendering only, so no number leaves it and nothing it
  draws can disagree with the map.

### 1a. The desktop distribution

The same system ships to testers as a Windows app (epic #229, ADR-0019). Nothing in the
request flow changes; only who runs each box:

- A Tauri shell spawns the frozen backend (`siege_coach_backend.desktop` via PyInstaller),
  which starts an embedded Postgres (`embedded_pg.py`, ADR-0017 made it extension-free),
  restores the first-run seed (`seed_restore.py`, ADR-0020), and serves the API plus the
  built React bundle from one loopback origin. The shell's webview is the "React chat UI"
  box above.
- The Anthropic, Voyage and r6data arrows go through the hosted proxy
  (`siege_coach_proxy/`, ADR-0018) when `PROXY_URL` is set, gated by a per-tester invite
  code. Dev and eval leave it unset and call vendors directly.
- `docs/proxy-deploy.md` is the proxy runbook; `docs/api-contract.md` section 2i is its wire
  contract.

## 2. The four data planes

The system is easiest to reason about as four planes with different trust models:

1. **Historical plane** — the Season 5 ranked dump + encyclopedia CSVs, loaded into
   Postgres by `db/load.py`. Queried by **LLM-generated SQL** (the only place the LLM is
   allowed to write SQL), with RAG-retrieved schema chunks and a retry-on-error loop.
2. **Live plane** — the r6data API behind a strict stack: `clients/r6data_client.py`
   (transport only) → `data/live_budget.py` (rate-limit ledger in Postgres) →
   `data/live_stats.py` (cache + normalization). The LLM only *selects* which fetched
   rows answer the question (`shape_live_rows()`); it never computes a stat.
3. **Replay plane** — local `.rec` files parsed by the sibling r6-rec-parser project,
   derived stats persisted by `data/replay_ingest.py`. Fully deterministic: Impact Score,
   coaching signals, and match history are pure Postgres reads + Python arithmetic. The
   LLM only narrates the result.
4. **Delivery plane** — CLI, FastAPI server, React UI. No business logic; the UI's only
   jobs are conversation state, the welcome/ingest flow, and rendering each answer
   variant (see [`api-contract.md`](api-contract.md)).

The design rule that falls out of these planes: **the LLM handles language (classify,
select, phrase); deterministic code handles every real computation.** See ADR-0004.

## 3. Request flow — question in, answer out

The full pipeline for every question, regardless of entry point:

```mermaid
flowchart TD
    Q["user question<br/>(+ history + gamertag when from the UI)"]
    RF["resolve_followup()  [LLM]<br/>rewrite follow-up into a standalone question<br/>(zero LLM calls on a conversation's first turn)"]
    CI["classify_intent()  [LLM]<br/>one call extracting intent + 11 fields<br/>(falls back to historical on any parse failure)"]

    Q --> RF --> CI

    CI -->|historical| SQLGEN["get_schema_context()<br/>RAG-retrieved schema chunks (in-process cosine)"]
    SQLGEN --> ASKSQL["ask_model() generates SQL  [LLM]"]
    ASKSQL --> RUNQ["run_query() against Postgres<br/>retry loop: on error, build_retry_prompt()<br/>and regenerate, up to max_retries"]

    CI -->|out_of_scope| OOS["fixed refusal message<br/>(no further LLM calls)"]

    CI -->|live_player| ST{"stat_type?"}
    ST -->|evaluation| EVAL["answer_evaluation()<br/>deterministic Impact Score<br/>+ LLM explanation prose"]
    ST -->|"weakest_map /<br/>first_shooter_win_rate /<br/>positioning_approach /<br/>accuracy_trend /<br/>recoil_control"| CS["answer_coaching_signal()<br/>100% local Postgres"]
    ST -->|match_history| MH["answer_match_history()<br/>100% local Postgres"]
    MH -->|"question is about<br/>exactly one match"| MD["answer_match_detail()<br/>round-by-round detail<br/>+ LLM explanation prose"]
    ST -->|"anything else<br/>(stats, operator_stats, ...)"| LIVE["answer_live()<br/>r6data API + cache<br/>+ shape_live_rows()  [LLM row selection]"]

    RUNQ --> NARR
    CS --> NARR
    MH --> NARR
    LIVE --> NARR
    NARR["narrate_rows()  [LLM, best-effort]<br/>1-3 sentences of coach prose attached to<br/>rows-type results. None on any failure —<br/>never blocks the underlying answer"]

    NARR --> OUT["result dict"]
    EVAL --> OUT
    MD --> OUT
    OOS --> OUT
    OUT --> DELIV["CLI print / JSON to the UI"]
```

Notes the diagram can't carry:

- `[LLM]` marks every model call; everything else is deterministic. All of them go
  through `ask_model()`.
- The `live_player` → `default_username` backfill happens between classify and dispatch:
  if the question names nobody and the UI supplied a signed-in gamertag, it's injected
  deterministically (no prompt changes).
- Narration is attached only to the four rows-shaped sources (`sql`, `live`,
  `replay_match_history`, `replay_coaching_signal`) when rows are non-empty and there's
  no error. Evaluation and match-detail answers carry their own `explanation` field
  instead (a different, richer prose step — `run_explanation_model()`).
- An agent can hand the narration step a `narration_context_note` describing what its rows
  actually cover. `_attach_narration()` pops it, so it shapes the prompt and never reaches the
  API response. `coaching_signal.py` uses it to state that its engagement totals span every map
  and both sides, since a question naming a map or side reaches the model even though no such
  filter was applied. `live.py` uses it on `operator_stats` to make the prose name which of the
  row's two win rates and two play counts it is quoting, so the sentence and the panel beside it
  can be reconciled (issue #299).
- Every live/replay agent follows the **never-raise contract**: failures fold into
  `{"error": ...}` or empty rows, never an exception across a boundary (ADR-0005).
- `agents/prompt_safety.py`'s `sanitize_untrusted()` is applied only to match-detail
  kill-feed lines (enemy gamertags) at prompt-assembly time, stripping them to a harmless
  charset before they reach the LLM. r6data-supplied row values and other row dumps are left
  untouched — charset-stripping would mangle legitimate data (dates, etc.) — and are instead
  covered by the data-not-instructions fence rule carried by both prose system prompts
  (`MATCH_DETAIL_EXPLANATION_SYSTEM_PROMPT`, `NARRATION_SYSTEM_PROMPT`) (issue #123).

## 4. One worked example — a historical question

Sequence for "Which operator has the highest win rate?" asked from the chat UI mid-conversation:

```mermaid
sequenceDiagram
    participant UI as React UI
    participant S as server.py
    participant D as dispatch.answer()
    participant M as ask_model()
    participant PG as Postgres

    UI->>S: POST /api/ask {question, history, gamertag}
    S->>D: resolve_followup(history, question)
    D->>M: rewrite into standalone question
    M-->>D: "Which operator has the highest win rate?"
    S->>D: answer(resolved_question, default_username=gamertag)
    D->>M: classify_intent(question)
    M-->>D: {"intent": "historical", ...}
    D->>PG: get_schema_context(question) — load schema_embeddings, cosine in-process
    PG-->>D: relevant schema chunks
    D->>M: schema chunks + question (SQL system prompt)
    M-->>D: generated SQL
    D->>PG: run_query(sql)
    alt SQL errors (bad column, syntax, ...)
        PG-->>D: error
        D->>M: build_retry_prompt(question, schema, sql, error)
        M-->>D: corrected SQL
        D->>PG: run_query(corrected sql)
    end
    PG-->>D: rows
    D->>M: narrate_rows(question, rows)
    M-->>D: "Tachanka tops the winrate table at ..." (or None on failure)
    D-->>S: {sql, rows, error: null, retries, source: "sql", narration}
    S-->>UI: 200 JSON
    Note over UI: narration goes in the chat bubble, rows render<br/>in the viz panel (the SQL itself is never shown), and the<br/>question/answer pair is appended to local history
```

## 5. Where the LLM is — and isn't

The project's signature constraint: six LLM call sites, each doing a *language* job, each
validating the model's output before trusting it. Everything numeric is deterministic.

| Call site | Module | Job | Guard against bad output |
|---|---|---|---|
| `resolve_followup()` | `dispatch.py` | Rewrite a follow-up into a standalone question | Skipped entirely on first turn; output must end in `?` or the original question is used; only the last `FOLLOWUP_MAX_TURNS` (6) turns are sent, each answer clipped to `FOLLOWUP_MAX_ANSWER_CHARS` (200) characters |
| `classify_intent()` | `router.py` | One JSON call: intent + usernames/platform/stat_type/operator/playlist/match_count/mode/season_named | Any parse failure falls back to `historical` (the well-tested SQL path); deterministic regex backfills a dropped `playlist`, a dropped `mode` on `match_history` questions (issue #9), and a `season_named` false negative on `stats` questions (issue #154) — the only direction it backfills, since a false negative silently redirects to the career-rollup data source |
| SQL generation + retry | `agents/sql.py` (driven by `dispatch.py`) | The only place the LLM writes SQL — against the historical dataset only | `run_query()` statement guardrails; retry loop feeds the DB error back; a SELECT of literals with no `FROM` is refused as unanswerable rather than executed, since its only "result" would be a sentence the model typed; never pointed at replay/live tables |
| `shape_live_rows()` | `agents/live.py` | Select which already-fetched live rows answer the question (including a `current_season` vs `career` scope pick for no-season `stats` questions, issue #154) | Every returned row is checked against the original set; an invented or altered row discards the whole selection |
| `narrate_rows()` | `agents/narration.py` | 1–3 sentences of coach prose over already-fetched rows | Additive and best-effort: empty/overlong output, a number that doesn't trace back to the shown rows/question/row-counts within 0–2dp rounding (issue #121), or any exception → `None`, consumers fall back to raw rows |
| `run_explanation_model()` | `agents/narration.py` | Richer prose for evaluation + match-detail answers | Never raises; output leaking excluded metric names (KOST etc.) is discarded |

**Proxy mode.** When `PROXY_URL` is set (the desktop build), none of these call sites talk
to Anthropic directly: `ask_model()`, the Voyage query embed in `schema_context.py`, and
`r6data_client._request()` post to `clients/proxy_client.py`, which forwards to the hosted
Siege Coach proxy with the user's invite code. Same kwargs, same return shapes, so nothing
above this line changes. Dev and eval leave `PROXY_URL` unset.

Deterministic by design (no LLM involvement, ever): Impact Score scoring
(`domain/impact_score.py`), coaching signals and match history/detail retrieval
(`data/replay_ingest.py`), the live-API cache and rate-limit budget
(`data/live_stats.py`, `data/live_budget.py`), replay ingestion, and the playlist-keyword
fallback in `router.py`.
