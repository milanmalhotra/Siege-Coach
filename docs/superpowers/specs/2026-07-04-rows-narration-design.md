# Rows Narration — Coach-Voice Prose for Rows Answers

**Status:** Approved in brainstorming, pending implementation plan.

**Context:** Rows-type answers (live season history, comparisons, historical SQL results) render
as raw JSON in the chat UI (`renderAnswer()` falls through to `JSON.stringify(result.rows)`), and
the CLI prints raw row dicts. This surfaced as a jarring bug during 3.5.3a's browser smoke test,
but it isn't a frontend bug — the pipeline has no step anywhere that turns rows into a human
answer. The evaluation path is the in-codebase precedent for the fix: it returns structured
`scores` AND a prose `explanation`, and each consumer picks what to render.

**Relation to the frontend mockups (2026-07-04-frontend-mockups-design.md):** in the mockup
end-state, a rows answer has two homes — prose in the chat bubble, and the raw rows in the viz
panel's data-table card. This feature builds the prose half and deliberately preserves the rows,
so nothing here is throwaway when the mockup UI is implemented.

## Decisions made during brainstorming

- **Prose + preserved rows**, not table-in-chat and not prose-replacing-rows: backend narration
  gives the coach a voice everywhere (web UI + CLI), while `rows` stays in the response for the
  future data-table card.
- **Both rows paths get narration** — live and SQL — for a consistent voice; one function covers
  both since both end in a rows list.
- **Backend placement** (in `agent.py`'s pipeline, not `server.py`): the server is a deliberately
  thin stateless wrapper; answer-shaping logic lives with the other `ask_model()` helpers, and the
  CLI benefits for free.
- **LLM narration over deterministic templates:** arbitrary SQL results are open-ended; per-shape
  templates are brittle and endless. Hallucination risk is handled by prompt discipline plus a
  fall-back-to-rows contract (a failed narration can only mean "no prose," never a wrong answer
  replacing the data).

## Design

### Data flow

After `answer()` produces its final result dict, one additive post-step runs **only when**
`source` is `"sql"` or `"live"`, `rows` is non-empty, and `error` is `None`:

```
result["narration"] = narrate_rows(question, rows)   # str | None
```

Nothing else in the result dict changes. `narration` joins `live_meta`/`scores` as an additive
field. The question passed is the same one `answer()` operated on (i.e. post-followup-resolution
when called via the server).

### `narrate_rows(question, rows) -> str | None`  (new, in `agent/agent.py`)

Lives beside the other LLM helpers (`classify_intent`, `shape_live_rows`, `resolve_followup`)
and follows the same house contract:

- **Input cap:** at most 30 rows are serialized into the prompt. If `len(rows) > 30`, only the
  first 30 are sent, with an explicit "of N total rows" note the prompt instructs the model to
  mention.
- **One `ask_model()` call** with a new `NARRATION_SYSTEM_PROMPT`: answer the user's question in
  1–3 sentences of plain coach voice, using ONLY values present in the rows — no markdown, no
  invented numbers, no computed statistics beyond simple phrasing of what's there.
- **Output validation** (same spirit as `resolve_followup`'s ends-with-"?" check): reject empty
  output and anything over 600 characters (a ramble or the rows dumped back). Rejection or any
  exception returns `None`.
- **Never raises.**

### Consumers

- **`frontend/src/App.jsx` `renderAnswer()`:** if `result.narration` is present, render it.
  Otherwise fall back to the existing `JSON.stringify(result.rows)` — the current behavior
  becomes the rare failure path instead of the default.
- **CLI `main()`:** prints the narration above the existing row printout when present. Rows
  still print in the terminal — there, seeing the data is a feature.
- **`agent/server.py`:** no changes; it already passes the whole result dict through as JSON.

### Error handling

`narrate_rows()` failing folds into a missing/`None` narration, and consumers degrade to exactly
today's behavior. No new failure modes enter the existing pipeline; rows answers with an `error`
or no rows skip narration entirely (no LLM call).

### Cost/latency

+1 `ask_model()` call per rows answer — the same price the evaluation path already pays for its
explanation step. Out-of-scope and evaluation answers pay nothing new.

## Testing

Unit tests mirroring `tests/test_agent_resolve_followup.py`'s mocked-`ask_model` pattern:

1. Happy path: mocked prose comes back → returned as-is.
2. Empty model output → `None`.
3. Overlong model output (>600 chars) → `None`.
4. `ask_model` raises → `None`.
5. Input cap: >30 rows → prompt contains exactly 30 rows and mentions the true total.
6. Gating at the `answer()` level: narration attached for a rows result; absent (and `ask_model`
   not called for narration) for evaluation, out-of-scope, errored, and empty-rows results.

No eval changes: `eval/run_eval.py` scores rows, and narration is an additive field.

## Out of scope

- Data-table rendering of rows in the UI (belongs to the mockup implementation phase).
- Narrating evaluation answers (they already have `explanation`).
- Caching narrations, or any change to `shape_live_rows()`'s selection behavior.
- Prompt-wording perfection — the narration prompt will need iteration against real questions,
  like every other prompt in this codebase.

## Success criteria

Asking "how did i perform in my last couple games?" in the chat UI yields a 1–3 sentence
coach-voice answer instead of a JSON array, the CLI shows the same sentence above its row
printout, and a deliberately failed narration (e.g. mocked empty output) degrades to today's
JSON rendering without an error.
