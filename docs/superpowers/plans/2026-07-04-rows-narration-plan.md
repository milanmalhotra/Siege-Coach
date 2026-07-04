# Rows Narration Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Rows-type answers (live + SQL) get a 1–3 sentence coach-voice prose `narration` field, so the chat UI and CLI stop showing raw JSON row dumps.

**Architecture:** A new `narrate_rows(question, rows)` LLM helper in `agent/agent.py` (same never-raise contract as `resolve_followup`/`shape_live_rows`), attached by `answer()` as an additive `result["narration"]` field for `sql`/`live` results with rows and no error. Consumers degrade to today's behavior when narration is `None`/absent.

**Tech Stack:** Python, pytest with `unittest.mock.patch`, React (one function edit).

**Spec:** `docs/superpowers/specs/2026-07-04-rows-narration-design.md`

## Global Constraints

- All LLM calls go through `ask_model()` (imported at top of `agent/agent.py`) — never call the Anthropic SDK directly.
- `narrate_rows()` NEVER raises — any failure returns `None` (house contract shared by `classify_intent`, `shape_live_rows`, `resolve_followup`).
- Input cap: at most **30** rows serialized into the prompt (`NARRATION_MAX_ROWS = 30`).
- Output rejection threshold: empty or **> 600** characters returns `None` (`NARRATION_MAX_CHARS = 600`).
- The `narration` field is ADDITIVE — no existing key in `answer()`'s result dict changes meaning or shape.
- Evaluation answers (result contains `"scores"`) and out-of-scope answers must NOT get narration and must NOT trigger an extra LLM call.
- Test command (Windows, repo root): `.\venv\Scripts\python.exe -m pytest <path> -v`
- No frontend automated tests (project convention) — the React change is verified by hand.
- Run every commit from the repo root on branch `rows-narration`.

---

### Task 1: `narrate_rows()` helper

**Files:**
- Modify: `agent/agent.py` (add `NARRATION_SYSTEM_PROMPT` + constants near `SHAPE_SYSTEM_PROMPT` at line ~37; add `narrate_rows()` directly after `shape_live_rows()` which ends at line ~389)
- Create: `tests/test_agent_narrate_rows.py`

**Interfaces:**
- Consumes: `ask_model(prompt, system=...)` (already imported in `agent/agent.py`), `json` (already imported).
- Produces: `narrate_rows(question: str, rows: List[Dict]) -> Optional[str]` — Task 2 calls exactly this name/signature. Also module constants `NARRATION_MAX_ROWS = 30`, `NARRATION_MAX_CHARS = 600`.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_agent_narrate_rows.py`:

```python
import json
from unittest.mock import patch

import agent

ROWS = [
    {"season": 42, "season_name": "System Override", "matches_played": 32,
     "matches_won": 15, "matches_lost": 17, "kd_ratio": 1.048, "player": "greasyjam"},
    {"season": 41, "season_name": "Silent Hunt", "matches_played": 80,
     "matches_won": 44, "matches_lost": 36, "kd_ratio": 0.967, "player": "greasyjam"},
]


def test_narrate_rows_returns_model_prose():
    prose = "You went 15-17 in System Override with a 1.05 K/D, down from 44-36 in Silent Hunt."
    with patch.object(agent, "ask_model", return_value=prose) as mock_ask_model:
        result = agent.narrate_rows("how did i perform in my last couple games?", ROWS)

    assert result == prose
    mock_ask_model.assert_called_once()
    prompt_arg = mock_ask_model.call_args[0][0]
    assert "how did i perform in my last couple games?" in prompt_arg
    assert "System Override" in prompt_arg


def test_narrate_rows_returns_none_for_empty_rows_without_calling_model():
    with patch.object(agent, "ask_model") as mock_ask_model:
        result = agent.narrate_rows("any question", [])

    assert result is None
    mock_ask_model.assert_not_called()


def test_narrate_rows_returns_none_when_model_returns_empty_string():
    with patch.object(agent, "ask_model", return_value="   "):
        result = agent.narrate_rows("any question", ROWS)

    assert result is None


def test_narrate_rows_returns_none_when_model_output_too_long():
    with patch.object(agent, "ask_model", return_value="x" * 601):
        result = agent.narrate_rows("any question", ROWS)

    assert result is None


def test_narrate_rows_returns_none_when_model_raises():
    with patch.object(agent, "ask_model", side_effect=RuntimeError("API down")):
        result = agent.narrate_rows("any question", ROWS)

    assert result is None


def test_narrate_rows_caps_prompt_at_30_rows_and_mentions_total():
    many_rows = [{"operator": f"op{i}", "rounds": i} for i in range(50)]
    with patch.object(agent, "ask_model", return_value="Plenty of operators.") as mock_ask_model:
        result = agent.narrate_rows("which operators do i play?", many_rows)

    assert result == "Plenty of operators."
    prompt_arg = mock_ask_model.call_args[0][0]
    assert "op29" in prompt_arg      # 30th row (0-indexed) is included
    assert "op30" not in prompt_arg  # 31st row is not
    assert "50" in prompt_arg        # true total is stated for the model to mention
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.\venv\Scripts\python.exe -m pytest tests/test_agent_narrate_rows.py -v`
Expected: 6 FAILED/ERROR with `AttributeError: <module 'agent'> does not have the attribute 'narrate_rows'` (the `patch.object` tests error; the direct-call tests fail).

- [ ] **Step 3: Implement**

In `agent/agent.py`, add the system prompt and constants immediately after `SHAPE_SYSTEM_PROMPT`'s closing `"""` (line ~37):

```python
NARRATION_MAX_ROWS = 30
NARRATION_MAX_CHARS = 600

NARRATION_SYSTEM_PROMPT = """You are a Rainbow Six Siege coach answering a player's question
from a list of data rows (JSON). Answer the question directly in 1-3 plain sentences, in a
friendly coach voice.

Rules:
- Use ONLY numbers and values present in the rows. Never invent, estimate, or compute new
  statistics beyond plainly restating what is there (long decimals may be rounded to 2 places).
- If a note says the rows shown are a subset of a larger total, mention the total row count.
- No markdown, no bullet points, no preamble -- respond with ONLY the answer sentences."""
```

Add `narrate_rows()` directly after `shape_live_rows()` (after line ~389). Note `Optional` must be added to the existing `typing` import at the top of the file if not already there (current import is `from typing import List, Dict` — extend it to `from typing import List, Dict, Optional`):

```python
def narrate_rows(question: str, rows: List[Dict]) -> Optional[str]:
    """
    Turns already-fetched rows into a 1-3 sentence coach-voice prose answer to the question,
    using ask_model() as a phrasing step -- never a computation step. Additive: callers attach
    the result as an extra field and every consumer falls back to rendering the raw rows when
    this returns None. Never raises: empty model output, output over NARRATION_MAX_CHARS
    (a ramble or the rows dumped back), or any exception folds into returning None, matching
    every other LLM-calling function's contract in this codebase. At most NARRATION_MAX_ROWS
    rows are sent to the model; the prompt states the true total so the model can mention it.
    """
    if not rows:
        return None

    shown = rows[:NARRATION_MAX_ROWS]
    note = ""
    if len(rows) > NARRATION_MAX_ROWS:
        note = f"\n\nNote: these are the first {NARRATION_MAX_ROWS} of {len(rows)} total rows."
    prompt = f"Question: {question}\n\nRows:\n{json.dumps(shown, default=str)}{note}"

    try:
        narration = ask_model(prompt, system=NARRATION_SYSTEM_PROMPT).strip()
        if not narration or len(narration) > NARRATION_MAX_CHARS:
            return None
        return narration
    except Exception:
        return None
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `.\venv\Scripts\python.exe -m pytest tests/test_agent_narrate_rows.py -v`
Expected: 6 passed.

- [ ] **Step 5: Run the full suite to check for regressions**

Run: `.\venv\Scripts\python.exe -m pytest -q`
Expected: 73 passed (67 existing + 6 new).

- [ ] **Step 6: Commit**

```bash
git add agent/agent.py tests/test_agent_narrate_rows.py
git commit -m "feat: add narrate_rows() for coach-voice prose over rows answers"
```

---

### Task 2: `answer()` attaches narration

**Files:**
- Modify: `agent/agent.py` (`answer()`, lines ~451–492)
- Test: `tests/test_agent_narrate_rows.py` (append)

**Interfaces:**
- Consumes: `narrate_rows(question: str, rows: List[Dict]) -> Optional[str]` from Task 1.
- Produces: `answer()` result dicts for `sql`/`live` sources with non-empty `rows` and `error is None` gain a `"narration"` key (value `str | None`). All other result dicts are unchanged and have NO `"narration"` key.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_agent_narrate_rows.py`:

```python
def _live_classification():
    return {"intent": "live_player", "usernames": ["greasyjam"],
            "platform": "uplay", "stat_type": "season_history"}


def test_answer_attaches_narration_for_live_rows_result():
    live_result = {"sql": None, "rows": ROWS, "error": None, "retries": 0,
                   "source": "live", "live_meta": {}}
    with patch.object(agent, "classify_intent", return_value=_live_classification()), \
         patch.object(agent, "answer_live", return_value=live_result), \
         patch.object(agent, "narrate_rows", return_value="Coach prose.") as mock_narrate:
        result = agent.answer("how did i perform?")

    assert result["narration"] == "Coach prose."
    mock_narrate.assert_called_once_with("how did i perform?", ROWS)


def test_answer_attaches_narration_for_sql_rows_result():
    sql_rows = [{"operator": "ash", "rounds": 120}]
    with patch.object(agent, "classify_intent",
                      return_value={"intent": "historical", "usernames": [],
                                    "platform": None, "stat_type": None}), \
         patch.object(agent, "ask_model", return_value="SELECT 1;"), \
         patch.object(agent, "run_query", return_value=sql_rows), \
         patch.object(agent, "narrate_rows", return_value="Ash prose.") as mock_narrate:
        result = agent.answer("most played operator?")

    assert result["source"] == "sql"
    assert result["narration"] == "Ash prose."
    mock_narrate.assert_called_once_with("most played operator?", sql_rows)


def test_answer_skips_narration_for_out_of_scope():
    with patch.object(agent, "classify_intent",
                      return_value={"intent": "out_of_scope"}), \
         patch.object(agent, "narrate_rows") as mock_narrate:
        result = agent.answer("what's the weather?")

    assert "narration" not in result
    mock_narrate.assert_not_called()


def test_answer_skips_narration_for_evaluation():
    eval_result = {"scores": {"operator": "Ace", "total": 61.0}, "explanation": "…",
                   "error": None, "retries": 0, "source": "live", "live_meta": {}}
    classification = {**_live_classification(), "stat_type": "evaluation"}
    with patch.object(agent, "classify_intent", return_value=classification), \
         patch.object(agent, "answer_evaluation", return_value=eval_result), \
         patch.object(agent, "narrate_rows") as mock_narrate:
        result = agent.answer("evaluate me")

    assert "narration" not in result
    mock_narrate.assert_not_called()


def test_answer_skips_narration_for_errored_live_result():
    errored = {"sql": None, "rows": [], "error": "No data returned.", "retries": 0,
               "source": "live", "live_meta": {}}
    with patch.object(agent, "classify_intent", return_value=_live_classification()), \
         patch.object(agent, "answer_live", return_value=errored), \
         patch.object(agent, "narrate_rows") as mock_narrate:
        result = agent.answer("how did i perform?")

    assert "narration" not in result
    mock_narrate.assert_not_called()
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.\venv\Scripts\python.exe -m pytest tests/test_agent_narrate_rows.py -v`
Expected: the 6 Task-1 tests pass; the 5 new tests FAIL (`KeyError: 'narration'` on the two attach tests; the three skip tests may pass trivially — that's fine, they're regression guards).

- [ ] **Step 3: Implement**

In `agent/agent.py`, add a private helper directly above `answer()` (line ~451):

```python
def _attach_narration(question: str, result: dict) -> dict:
    """Additively attach coach-voice prose to rows-type results. Evaluation results carry
    "scores" (their prose is the existing "explanation") and are skipped; so are errored,
    empty-rows, and out_of_scope results. Mutates and returns `result` for return-site use."""
    if (
        result.get("source") in ("sql", "live")
        and "scores" not in result
        and result.get("rows")
        and result.get("error") is None
    ):
        result["narration"] = narrate_rows(question, result["rows"])
    return result
```

Then change two return sites inside `answer()`:

1. The live delegation (currently `return answer_live(question, classification)` at line ~475):

```python
        return _attach_narration(question, answer_live(question, classification))
```

(The `answer_evaluation` return on the line above it stays untouched — `_attach_narration` would skip it anyway, but there's no reason to wrap it.)

2. The SQL success return (currently line ~486):

```python
            return _attach_narration(
                question,
                {"sql": generated_sql, "rows": rows, "error": None, "retries": attempt, "source": "sql"},
            )
```

Also update `answer()`'s docstring line `Returns {sql, rows, error, retries, source, live_meta}.` to:

```python
    Returns {sql, rows, error, retries, source, live_meta, narration}.
    ...
    narration is only present on sql/live results that returned rows without an error:
    a 1-3 sentence coach-voice prose answer, or None when narration failed (consumers
    fall back to rendering the raw rows).
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `.\venv\Scripts\python.exe -m pytest tests/test_agent_narrate_rows.py -v`
Expected: 11 passed.

- [ ] **Step 5: Run the full suite to check for regressions**

Run: `.\venv\Scripts\python.exe -m pytest -q`
Expected: 78 passed (73 + 5 new). Note `eval/run_eval.py` is untouched — narration is an additive key and eval scores `rows`.

- [ ] **Step 6: Commit**

```bash
git add agent/agent.py tests/test_agent_narrate_rows.py
git commit -m "feat: attach narration to rows answers in answer()"
```

---

### Task 3: Consumers — CLI printout and chat UI rendering

**Files:**
- Modify: `agent/agent.py` (`main()`, the `else:` rows branch at lines ~568–574)
- Modify: `frontend/src/App.jsx` (`renderAnswer()`, lines 5–13)

**Interfaces:**
- Consumes: `result["narration"]` (`str | None`, may be absent) from Task 2.
- Produces: user-facing output only; nothing downstream consumes these.

- [ ] **Step 1: Update the CLI**

In `agent/agent.py` `main()`, the rows branch currently reads:

```python
    else:
        rows = result["rows"]
        print(f"{len(rows)} row(s) returned:")
```

Change it to print narration first when present (rows still print — in a terminal, seeing the data is a feature):

```python
    else:
        if result.get("narration"):
            print(f"{result['narration']}\n")
        rows = result["rows"]
        print(f"{len(rows)} row(s) returned:")
```

- [ ] **Step 2: Update the frontend**

In `frontend/src/App.jsx`, `renderAnswer()` currently reads:

```javascript
function renderAnswer(result) {
  if (result.error) {
    return result.error
  }
  if ('scores' in result) {
    return result.explanation || 'No explanation available.'
  }
  return JSON.stringify(result.rows)
}
```

Change the fall-through so narration wins and raw JSON becomes the failure-path fallback:

```javascript
function renderAnswer(result) {
  if (result.error) {
    return result.error
  }
  if ('scores' in result) {
    return result.explanation || 'No explanation available.'
  }
  if (result.narration) {
    return result.narration
  }
  return JSON.stringify(result.rows)
}
```

- [ ] **Step 3: Run the full suite (regression only — no new automated tests in this task)**

Run: `.\venv\Scripts\python.exe -m pytest -q`
Expected: 78 passed. (No frontend test suite exists by project convention; UI verification is Step 4.)

- [ ] **Step 4: Manual end-to-end verification**

1. Start backend from repo root: `.\venv\Scripts\python.exe -m uvicorn server:app --port 8000 --app-dir agent`
2. Start frontend: `cd frontend; npm run dev`
3. In the chat UI at http://localhost:5173 ask: `how did greasyjam perform in his last couple games?`
   Expected: a 1–3 sentence prose answer (season names + real numbers), NOT a JSON array.
4. CLI check from repo root: `.\venv\Scripts\python.exe agent\agent.py "how did greasyjam perform in his last couple games?"`
   Expected: the prose sentence printed above the existing `N row(s) returned:` block.
5. Stop both servers.

- [ ] **Step 5: Commit**

```bash
git add agent/agent.py frontend/src/App.jsx
git commit -m "feat: render narration in chat UI and CLI for rows answers"
```

---

## Self-Review Notes

- **Spec coverage:** narrate_rows contract + cap + thresholds (Task 1), answer() gating incl. evaluation/out-of-scope/error/empty exclusions (Task 2), both consumers + fallback behavior + manual success criteria from the spec (Task 3). Eval untouched throughout.
- **Type consistency:** `narrate_rows(question: str, rows: List[Dict]) -> Optional[str]` used identically in Tasks 1–2; `_attach_narration(question: str, result: dict) -> dict` defined and used only in Task 2.
- **Counts:** full-suite expectations (67 → 73 → 78) assume the suite currently passes at 67; if other work lands first, treat the deltas (+6, +5) as the requirement, not the absolute numbers.
