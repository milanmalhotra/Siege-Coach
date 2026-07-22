# ask_model() Hardening — Design (Issue #27)

**Date:** 2026-07-10
**Status:** Shipped in v3.24
**Origin:** architecture review 2026-07-10 (`docs/architecture-review-2026-07-10.md`, §3.4),
filed as GitHub issue #27. Phase A of the review roadmap.
**Process note:** the user delegated all design decisions for this task ("choose the best
options/path") — decisions below were made autonomously and the reasoning is recorded in
place of the usual Q&A.

## Problem

`agent/model.py`'s `ask_model()` — the single door for every LLM call — currently has:

1. **No temperature control.** Every call runs at the Anthropic default (1.0), including
   the decision steps (intent classification, SQL generation, row shaping,
   follow-up resolution) that the eval suites score against exact expected values. Some
   observed flakiness (e.g. the router intermittently dropping "casual" → quick-match,
   patched with a regex fallback in v3.20) is plausibly sampling variance.
2. **Implicit, unconfigurable retry/timeout.** The installed SDK (anthropic 0.115.0)
   *does* retry — `DEFAULT_MAX_RETRIES = 2`, exponential backoff, on connection errors,
   408/409/429 and 5xx — a correction to the architecture review's "nothing retries"
   claim. But the retry count and the request timeout (SDK default: 10 minutes) are
   invisible and untunable. A 529-overload burst can outlast 2 retries; a hung request
   blocks a question for 10 minutes.
3. **Hardcoded model name** (`claude-sonnet-4-6` as a parameter default).
4. **No token/call accounting.** The free r6data API has a full budget ledger
   (`live_budget.py`); the paid Anthropic API has nothing.

## Decisions

### D1. Temperature: default 0.0, prose call sites explicitly opt up

`ask_model()` gains `temperature: float = 0.0`.

- **Decision-step call sites need no edit** and become deterministic via the new default:
  `classify_intent` (router.py), SQL generation + retry (agent.py), `shape_live_rows`,
  `resolve_followup`.
- **Prose call sites explicitly pass `temperature=1.0`** to preserve today's behavior
  exactly: `narrate_rows` and `_run_explanation_model` (which covers the operator/roster
  evaluation explanations and the match-detail summary — all three explanation prompts
  flow through it).

**Alternatives rejected:**
- *Explicit temperature at every call site, no default change* — sprinkles magic numbers
  across 7 sites and leaves future call sites nondeterministic by omission.
- *Named presets ("decision"/"prose")* — over-engineering for exactly two categories.

### D2. Retries/timeout: configure the SDK, don't wrap it

No new dependency, no hand-rolled backoff. The client is constructed with:

- `max_retries` from `ANTHROPIC_MAX_RETRIES` (default **4**, up from the SDK's 2 —
  sized for 529-overload bursts).
- `timeout` from `ANTHROPIC_TIMEOUT_SECS` (default **60.0** — generous for 2048-token
  responses, instead of the SDK's 10-minute default).

The SDK's retryable-status set (connection errors, 408/409/429/5xx) is documented in the
module docstring so nobody re-litigates it.

**Alternative rejected:** a tenacity/hand-rolled retry wrapper — duplicates machinery the
SDK already has, adds a dependency.

### D3. Model name: env-configurable

`ANTHROPIC_MODEL` env var, default `claude-sonnet-4-6` (current behavior). The `model`
parameter becomes `Optional[str] = None`, meaning "use the configured default" — callers
that pass an explicit model still win.

### D4. Token/call accounting: module counters behind a lock

Module-level counters — `calls`, `input_tokens`, `output_tokens` — updated from
`response.usage` after each successful call, guarded by a `threading.Lock` (the FastAPI
server runs handlers in a threadpool, so concurrent `ask_model()` calls are possible).

Public accessors:
- `get_usage() -> dict` — returns a copy of the counters.
- `reset_usage() -> None` — zeroes them (for tests and future per-run reporting).

**Deliberately NOT wired to logging or the CLI in this issue** — that is #25's job
(structured logging). This issue only makes the numbers exist. **Alternatives rejected:**
returning usage from `ask_model()` (changes every caller's contract); a callback hook
(over-engineered with no consumer yet).

## API after the change

```python
# agent/model.py
DEFAULT_MODEL = os.getenv("ANTHROPIC_MODEL", "claude-sonnet-4-6")
MAX_RETRIES = int(os.getenv("ANTHROPIC_MAX_RETRIES", "4"))
TIMEOUT_SECS = float(os.getenv("ANTHROPIC_TIMEOUT_SECS", "60"))

def ask_model(prompt, system=None, model=None, temperature=0.0) -> str: ...
def get_usage() -> dict: ...   # {"calls": int, "input_tokens": int, "output_tokens": int}
def reset_usage() -> None: ...
```

`.env.example` gains the three new (optional) variables with comments.

## Call-site changes

| Call site | File | Change |
|---|---|---|
| `classify_intent` | router.py | none (inherits temp 0) |
| SQL generation + retry loop | agent.py | none (inherits temp 0) |
| `shape_live_rows` | agent.py | none (inherits temp 0) |
| `resolve_followup` | agent.py | none (inherits temp 0) |
| `narrate_rows` | agent.py | pass `temperature=1.0` |
| `_run_explanation_model` | agent.py | pass `temperature=1.0` |

## Testing

New `tests/test_model.py`, mocking the Anthropic client (never a real API call):

- default call passes `temperature=0.0` and the configured default model
- explicit `temperature`/`model` arguments pass through
- client is constructed with the env-derived `max_retries`/`timeout`
- usage counters increment from `response.usage` across calls; `reset_usage()` zeroes;
  `get_usage()` returns a copy (mutating it doesn't corrupt the counters)
- a raised API error does not increment `calls`

Plus two focused tests in the existing agent-side test files: patch `agent.ask_model` and
assert `narrate_rows` and `_run_explanation_model` invoke it with `temperature=1.0`
(keyword inspection on the mock), so a future refactor can't silently drop the prose
opt-up.

## Eval plan

After implementation: full run of all three suites (historical `run_eval.py`, live smoke
`run_live_smoke.py` without `--live`, API `run_api_eval.py`). Expected: 49/49, 33/33, 7/7.

**Accepted risk:** temperature 0 can turn a previously lucky-passing case into a
*deterministic* failure (the argmax completion is wrong where sampling sometimes got it
right). That is signal, not regression — if it happens, investigate the case and fix
forward (prompt or code), don't revert the temperature change. Record the outcome either
way in CHANGELOG (v3.24).

## Out of scope

- Logging/metrics integration for the usage counters (#25).
- `max_tokens` tuning (unchanged at 2048).
- Any prompt changes.
- Per-call-site model selection.
