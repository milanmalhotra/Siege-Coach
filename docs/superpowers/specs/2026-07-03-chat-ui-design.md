# Personal Local Chat UI — FastAPI + React Design (Phase 3.5.3a)

**Status:** Approved for implementation planning

**Context:** Phase 3.5.3 ("chat UI") was originally blocked on a web-vs-installed-app decision,
because the assumed end-state was an installed desktop app specifically so it could access local
`.rec` replay files. The 3.5.5 spec (`2026-07-03-replay-ingestion-design.md`) resolved that: replay
ingestion runs as an on-demand scan piggybacking on the existing CLI invocation, independent of
whatever UI sits on top, which removes the forced dependency entirely.

This brainstorm re-opened the web-vs-installed question directly and resolved it: a **local web
server** (a small Python backend the user runs on their own machine, with a browser frontend
talking to it over HTTP) gets full local filesystem/DB access — the same access the CLI already
has today — without needing Electron/Tauri or any installed-app packaging. The browser itself never
touches the filesystem; the backend does, exactly like `agent.py`'s `main()` does today.

**Scope split:** this session's discussion also surfaced a second, much larger idea — a publicly
deployed portfolio demo allowing arbitrary visitors to ask questions (including uploading their own
`.rec` files for personalized coaching), with real cost exposure to the project owner's Anthropic
and r6data API keys. That has a fundamentally different risk profile (multi-tenant data isolation,
abuse handling, a hard budget cap) than a personal single-user local tool. Per "scope each version
brutally," this was explicitly split out as **Phase 3.5.3b**, to be brainstormed separately once
3.5.3a exists and works. This spec covers **3.5.3a only**: the personal local chat UI, single user
(the project owner), full feature set, no public exposure.

**A corrected misconception, worth recording:** "installed app" was briefly considered as a way to
better restrict/control who could use a public-facing version and to protect API budget. This is
backwards for the budget concern specifically — an installed app calling the Anthropic/r6data APIs
directly from an arbitrary user's machine would require shipping the project owner's API key
inside the distributed binary (extractable, unable to be rate-limited by the owner at all), which
is strictly worse than a web app's backend, where the key never leaves the owner's server and every
request can be rate-limited/budget-capped in code. This reasoning is preserved here so it isn't
re-litigated when 3.5.3b is eventually brainstormed.

## In scope for this pass (3.5.3a)

- A FastAPI backend (`agent/server.py`) exposing one endpoint, `POST /api/ask`, wrapping the
  existing, unchanged `answer()` pipeline.
- Real conversational follow-up support via a new `resolve_followup(history, question) -> str`
  step: rewrites a follow-up question into a fully self-contained standalone question using prior
  turns, then hands off to the existing `classify_intent`/`answer()` pipeline unchanged. Skipped
  entirely (no LLM call) when there's no history yet.
- A React + Vite single-page frontend: a chat view (scrolling message list + input box),
  conversation history held in React state only (not persisted), resent to the backend with every
  request since the backend itself stays fully stateless per-request.
- CORS restricted to localhost origins only.
- The existing CLI (`agent.py`'s `main()`) continues to work completely unchanged, side by side
  with the new web UI — this feature is additive, not a replacement.

## Explicitly out of scope (deferred to 3.5.3b or later)

- Any public deployment, hosting, or multi-tenant concerns.
- Budget caps / rate limiting for a shared API key (only matters once there are visitors other
  than the project owner).
- Visitor-uploaded `.rec` files via the browser (technically straightforward as a file-picker/
  drag-and-drop upload — browsers fully support user-initiated local file uploads without needing
  an installed app — but there's no reason to build it before 3.5.3b needs it).
- Chart/graph/image visualization of answers, alongside the existing text answers. Explicitly
  flagged by the user as a real future want, not designed now — this spec's API response shape
  (the existing `answer()` dict, unchanged) and the frontend's component structure aren't expected
  to need rework to add this later, but no chart-specific plumbing is being built in this pass.
- A single-command dev workflow or a production build step (FastAPI serving a built static React
  bundle). Two dev processes (`uvicorn` + `npm run dev`) is fine for personal daily use; noted as a
  nice-to-have, and notably the same shape a future single-container public deployment would want,
  so nothing here is wasted if 3.5.3b goes that direction.
- Frontend automated testing — this project's testing investment has stayed backend/eval-focused;
  a personal-use chat UI's correctness is verified by hand for v1.

## Architecture

```
React SPA (Vite dev server, e.g. localhost:5173)
  -> user types a question; frontend holds the full chat history for this
     session in React state (array of {question, answer, ...} pairs)
  -> POST /api/ask {question, history} to FastAPI backend (localhost:8000)
       -> if history non-empty: resolve_followup(history, question)
          -> standalone_question (new function, one ask_model() call,
             never raises -- falls back to the original question on any
             failure)
          if history empty: skipped entirely, no extra LLM call
       -> answer(standalone_question) -- EXISTING function, unchanged
       -> returns the existing result dict (sql/rows/error/retries/source/
          live_meta/scores/explanation) as JSON -- same shape the CLI
          already prints today
  -> frontend renders based on `source` (out_of_scope / live / sql /
     evaluation), mirroring agent.py's main()'s existing branching logic,
     just as UI instead of print()
  -> frontend appends {question (as originally typed by the user), answer}
     to its history state for the next turn
```

The backend is stateless per-request throughout — no server-side session store, no cookies. The
browser holds the running conversation and resends it every turn, consistent with how every other
function in this codebase avoids cross-request state.

### Components

- **`agent/server.py`** (new): FastAPI app, single `POST /api/ask` endpoint. Request body:
  `{"question": str, "history": [{"question": str, "answer": str}, ...]}`. The whole handler is
  wrapped in try/except, returning a structured JSON error (reusing `answer()`'s existing
  `{"error": str, ...}` convention) instead of a default 500 page on any unexpected failure.
- **`resolve_followup(history, question) -> str`** (new, likely alongside the other `answer_*`
  functions in `agent/agent.py`): one plain-text `ask_model()` call (no JSON parsing needed, a
  simpler contract than `classify_intent`'s) with a system prompt instructing it to rewrite a
  follow-up into a fully self-contained question given the prior turns, or return it unchanged if
  it's already self-contained. Never raises, matching every other LLM-calling function's contract
  in this codebase.
- **`frontend/`** (new directory): a React + Vite single-page app. One chat view component:
  scrolling message list + input box. Conversation state lives in `useState`, not persisted —
  refreshing the page starts a new conversation, which is normal chat-app behavior for v1.
- **CORS**: configured on the FastAPI app to allow only localhost origins for this pass.

## Error handling

- `resolve_followup()` never raises — same never-raise contract as every other LLM-calling
  function here (`classify_intent`, `shape_live_rows`, etc.). Any failure folds into returning the
  original, unmodified question, so a resolution glitch degrades to "treated as standalone" rather
  than crashing the turn.
- `/api/ask` catches all exceptions, returning a structured JSON error rather than letting a 500
  leak through, so the frontend always has something sensible to render.
- The frontend renders `answer()`'s `"error"` field inline in the chat log as that turn's response
  (styled distinctly) rather than blocking further input — the user can keep chatting after an
  error.
- No new failure modes are introduced in the existing `answer()` pipeline itself — this feature
  only wraps it.

## Testing

- Unit tests for `resolve_followup()`: empty history → returns the question unchanged and asserts
  `ask_model()` was never called (mocked); non-empty history → asserts the expected prompt shape
  reaches `ask_model()`, using the same mocking pattern already used for other LLM-calling function
  tests in this codebase.
- A FastAPI `TestClient` test for `/api/ask`: a valid request returns 200 with the expected result
  shape; a malformed request body is handled gracefully (422 or a clean error, not a crash).
- No formal frontend test suite for v1 (see "Explicitly out of scope").
- No new eval cases needed — `resolve_followup()` sits in front of the existing, already-eval-
  tested `answer()` pipeline and doesn't change its behavior when history is empty, which is what
  `eval/run_eval.py` will keep calling.

## Open items to verify during implementation

- Exact system prompt wording for `resolve_followup()` — needs iteration against real follow-up
  phrasing once built, same as every other prompt in this codebase.
- Whether the resolved standalone question should ever be surfaced to the user (e.g. a debug/
  verbose mode) for troubleshooting misresolved follow-ups, or stay fully internal. Leaning toward
  internal-only for v1, but not firmly decided.
