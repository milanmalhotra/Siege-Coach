# Backend Logging (#25) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add `logging` at every never-raise swallow point in the backend (21 sites across 6
modules) and one INFO-level timing/summary line per `answer()` call, with zero behavior change.

**Architecture:** A new `agent/logging_config.py` module provides one `configure_logging()`
function, called once by each entrypoint (`agent.py`'s CLI `main()`, `server.py`'s module load).
Every backend module gets a `logger = logging.getLogger(__name__)`. Each existing
`except Exception: return <fallback>` gets exactly one added `logger.exception(...)` (real
failures) or `logger.warning(...)` (routine/expected outcomes) line — no control-flow changes.
`answer()` (`agent/agent.py`) additionally gets `time.monotonic()` timing around each phase and
logs one INFO summary line before each `return`.

**Tech Stack:** Python stdlib `logging` only. No new dependencies.

## Global Constraints

- Zero behavior change: every function's return value, exceptions caught, and control flow stay
  exactly as they are today. Only `logger.*` calls are added.
- `logger.exception(...)` for real failures (with traceback); `logger.warning(...)` (no
  traceback) for routine/expected outcomes — see the level column in each task's site table.
- Log destination is stderr only via `logging.basicConfig`, level from `LOG_LEVEL` env var
  (default `INFO`). No file output, no JSON, no log aggregation.
- Full regression (`pytest tests/`, all three eval suites) must stay green throughout; run the
  full pytest suite at the end of every task, not just the new tests.
- Reference spec: `docs/superpowers/specs/2026-07-11-logging-design.md`.
- Working directory for every command below: the repo root (`agent/`, `tests/`, etc. are
  relative to it). Python interpreter: `../../../venv/Scripts/python.exe` (relative to this
  worktree) — the system `python` is a broken 3.8 install.

---

### Task 1: Logging setup module and entrypoint wiring

**Files:**
- Create: `agent/logging_config.py`
- Modify: `agent/agent.py:8-27` (add `import logging_config`), `agent/agent.py:794-800` (call
  `configure_logging()` at the top of `main()`)
- Modify: `agent/server.py:1-23` (add `import logging_config`, call `configure_logging()` before
  `app = FastAPI()`)
- Modify: `.env.example`
- Test: `tests/test_logging.py` (new file)

**Interfaces:**
- Produces: `logging_config.configure_logging() -> None` — idempotent, reads `LOG_LEVEL` env var
  (default `"INFO"`), calls `logging.basicConfig(level=..., format=..., stream=sys.stderr)`.
  Every later task's `logger.exception(...)`/`logger.warning(...)` calls rely on this having run
  in `main()`/`server.py` for output to actually appear (tests don't need it — `caplog` captures
  regardless of `basicConfig`).

- [ ] **Step 1: Write the failing tests**

Create `tests/test_logging.py`:

```python
"""Backend logging (#25): logging_config setup, swallow-point instrumentation, and the
per-answer() timing summary line. Representative coverage per module, not per site --
see docs/superpowers/specs/2026-07-11-logging-design.md."""
import logging

import logging_config


# --- logging_config ---------------------------------------------------------

def test_configure_logging_sets_level_from_env(monkeypatch):
    monkeypatch.setenv("LOG_LEVEL", "DEBUG")
    monkeypatch.setattr(logging_config, "_configured", False)
    root = logging.getLogger()
    original_level = root.level
    original_handlers = root.handlers[:]
    try:
        logging_config.configure_logging()
        assert root.level == logging.DEBUG
    finally:
        root.setLevel(original_level)
        root.handlers[:] = original_handlers


def test_configure_logging_is_idempotent(monkeypatch):
    monkeypatch.delenv("LOG_LEVEL", raising=False)
    monkeypatch.setattr(logging_config, "_configured", False)
    root = logging.getLogger()
    original_level = root.level
    original_handlers = root.handlers[:]
    try:
        logging_config.configure_logging()
        handlers_after_first = len(root.handlers)
        logging_config.configure_logging()
        assert len(root.handlers) == handlers_after_first
    finally:
        root.setLevel(original_level)
        root.handlers[:] = original_handlers
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `../../../venv/Scripts/python.exe -m pytest tests/test_logging.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'logging_config'`

- [ ] **Step 3: Create `agent/logging_config.py`**

```python
"""One-time stderr logging setup, called by both entrypoints (agent.py's CLI main() and
server.py's module load) so LOG_LEVEL is honored regardless of which one runs first."""
import logging
import os
import sys

_configured = False


def configure_logging() -> None:
    global _configured
    if _configured:
        return
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stderr,
    )
    _configured = True
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `../../../venv/Scripts/python.exe -m pytest tests/test_logging.py -v`
Expected: PASS (2 tests)

- [ ] **Step 5: Wire `configure_logging()` into `agent/agent.py`**

In the import block (`agent/agent.py:8-24`), add `import logging_config` after `import
replay_ingest` (line 23):

```python
import evaluation
import replay_ingest
import logging_config
```

In `main()` (`agent/agent.py:794-800`), call it as the first line:

```python
def main():
    import sys
    logging_config.configure_logging()
    if len(sys.argv) < 2:
        print("Usage: python agent/agent.py \"your question here\"")
        sys.exit(1)
```

- [ ] **Step 6: Wire `configure_logging()` into `agent/server.py`**

Replace the top of `agent/server.py` (lines 1-23):

```python
"""
FastAPI backend for the personal local chat UI (Phase 3.5.3a). Wraps the existing, unchanged
agent.answer() pipeline behind one endpoint. Stateless per-request -- the browser holds the
running conversation and resends it every turn, consistent with how every other function in
this codebase avoids cross-request state. Personal/local use only: CORS is restricted to
localhost origins, no auth, no multi-tenant concerns (see Phase 3.5.3b for that, not yet built).

Run from within this directory: uvicorn server:app --reload --port 8000
"""

import logging
import threading
from pathlib import Path
from typing import List, Optional

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

import agent
import live_stats
import replay_ingest
import logging_config

logging_config.configure_logging()
logger = logging.getLogger(__name__)

app = FastAPI()
```

- [ ] **Step 7: Add `LOG_LEVEL` to `.env.example`**

Read `.env.example` first to find the right insertion point (alongside the other runtime knobs,
e.g. near `DATABASE_URL`), then add one line:

```
LOG_LEVEL=INFO
```

- [ ] **Step 8: Run the full test suite**

Run: `../../../venv/Scripts/python.exe -m pytest tests/ -q`
Expected: all tests pass (206 existing + 2 new = 208), no failures or errors, no import cycle
between `agent.py`/`server.py`/`logging_config.py`.

- [ ] **Step 9: Commit**

```bash
git add agent/logging_config.py agent/agent.py agent/server.py .env.example tests/test_logging.py
git commit -m "feat(agent): add logging setup module, wire into both entrypoints (#25)"
```

---

### Task 2: Instrument `agent/agent.py` (6 swallow points + `answer()` timing summary)

**Files:**
- Modify: `agent/agent.py` (6 swallow sites + `answer()`)
- Test: `tests/test_logging.py` (append)

**Interfaces:**
- Consumes: `logger` (module-level, already exists at `agent/agent.py:27`)
- Produces: `_log_answer_summary(question, classification, result, *, classify_ms, fetch_ms=None,
  narrate_ms=None, total_ms) -> None` — used only within `answer()`, not exported.

#### Part A: swallow-point logging (5 of the 6 sites — the 6th, the SQL retry loop, is folded
into Part B since it shares code with the timing change)

- [ ] **Step 1: Write the failing test**

Append to `tests/test_logging.py` (add `import agent` to the top import block first, alongside
`import logging_config`):

```python
import agent
```

Then append at the end of the file:

```python
# --- agent.py ----------------------------------------------------------------

def test_fetch_operator_roles_logs_exception_on_db_error(caplog, monkeypatch):
    def raise_db_error():
        raise Exception("DB down")
    monkeypatch.setattr(agent, "get_conn", raise_db_error)

    with caplog.at_level(logging.ERROR):
        result = agent._fetch_operator_roles(["Ash"])

    assert result == {}
    assert any("_fetch_operator_roles" in r.message for r in caplog.records)
    assert any(r.levelno == logging.ERROR for r in caplog.records)
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `../../../venv/Scripts/python.exe -m pytest tests/test_logging.py::test_fetch_operator_roles_logs_exception_on_db_error -v`
Expected: FAIL — no log record matches (the swallow point doesn't log yet)

- [ ] **Step 3: Add logging to the 5 sites**

`agent/agent.py:195-204` (`_fetch_operator_roles`) — replace:

```python
def _fetch_operator_roles(operator_names: List[str]) -> Dict[str, dict]:
    names = [n.strip() for n in operator_names if n]
    if not names:
        return {}
    try:
        conn = get_conn()
        try:
            cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
            cur.execute("SELECT name, roles, side FROM operators WHERE name = ANY(%s)", (names,))
            return {row["name"]: dict(row) for row in cur.fetchall()}
        finally:
            conn.close()
    except Exception:
        logger.exception("_fetch_operator_roles failed for operators=%r", names)
        return {}
```

`agent/agent.py:207-211` (`_run_explanation_model`) — replace:

```python
def _run_explanation_model(prompt: str, system: str) -> Optional[str]:
    try:
        explanation = ask_model(prompt, system=system, temperature=1.0).strip()
    except Exception:
        logger.exception("_run_explanation_model failed")
        return None
```

`agent/agent.py:507-517` (`shape_live_rows`, tail) — replace:

```python
    try:
        text = re.sub(r"^```(?:json)?\s*", "", raw.strip(), flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
        shaped = json.loads(text.strip())
        if not isinstance(shaped, list) or not shaped:
            return rows
        if not all(_canonical(r) in original_by_canonical for r in shaped):
            return rows  # model altered/invented a row -- don't trust it
        return shaped
    except (json.JSONDecodeError, ValueError, TypeError):
        logger.warning("shape_live_rows: model output failed to parse/validate, "
                        "falling back to original rows")
        return rows
```

`agent/agent.py:539-545` (`narrate_rows`, tail) — replace:

```python
    try:
        narration = ask_model(prompt, system=NARRATION_SYSTEM_PROMPT, temperature=1.0).strip()
        if not narration or len(narration) > NARRATION_MAX_CHARS:
            return None
        return narration
    except Exception:
        logger.exception("narrate_rows failed")
        return None
```

`agent/agent.py:785-791` (`resolve_followup`, tail) — replace:

```python
    try:
        resolved = ask_model(prompt, system=FOLLOWUP_RESOLUTION_SYSTEM_PROMPT).strip()
        if not resolved or not resolved.endswith("?"):
            return question
        return resolved
    except Exception:
        logger.exception("resolve_followup failed")
        return question
```

- [ ] **Step 4: Run the test to verify it passes**

Run: `../../../venv/Scripts/python.exe -m pytest tests/test_logging.py -v`
Expected: PASS (all tests so far)

- [ ] **Step 5: Run the full test suite and commit**

Run: `../../../venv/Scripts/python.exe -m pytest tests/ -q`
Expected: all pass

```bash
git add agent/agent.py tests/test_logging.py
git commit -m "feat(agent): log agent.py swallow points (#25)"
```

#### Part B: SQL retry loop logging + `answer()` timing summary line

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_logging.py`:

```python
# --- answer() summary line ---------------------------------------------------

def test_answer_logs_summary_line_for_sql_source(caplog):
    fake_classification = {"intent": "historical"}
    with patch.object(agent, "classify_intent", return_value=fake_classification), \
         patch.object(agent, "get_schema_context", return_value="schema"), \
         patch.object(agent, "ask_model", return_value="SELECT 1;"), \
         patch.object(agent, "run_query", return_value=[{"x": 1}]):
        with caplog.at_level(logging.INFO):
            result = agent.answer("How many rounds?", narrate=False)

    assert result["source"] == "sql"
    summary_lines = [r.message for r in caplog.records if r.message.startswith("answer ")]
    assert len(summary_lines) == 1
    line = summary_lines[0]
    assert "intent=historical" in line
    assert "source=sql" in line
    assert "retries=0" in line
    assert "classify_ms=" in line
    assert "fetch_ms=" in line
    assert "total_ms=" in line


def test_answer_logs_summary_line_for_out_of_scope_source(caplog):
    fake_classification = {"intent": "out_of_scope"}
    with patch.object(agent, "classify_intent", return_value=fake_classification):
        with caplog.at_level(logging.INFO):
            result = agent.answer("What's the weather?")

    assert result["source"] == "out_of_scope"
    summary_lines = [r.message for r in caplog.records if r.message.startswith("answer ")]
    assert len(summary_lines) == 1
    line = summary_lines[0]
    assert "intent=out_of_scope" in line
    assert "source=out_of_scope" in line
    assert "classify_ms=" in line
    assert "total_ms=" in line
```

Add `from unittest.mock import patch` to the top import block of `tests/test_logging.py` if not
already present.

- [ ] **Step 2: Run the tests to verify they fail**

Run: `../../../venv/Scripts/python.exe -m pytest tests/test_logging.py -k answer_logs -v`
Expected: FAIL — no `"answer "`-prefixed log record exists yet

- [ ] **Step 3: Add `import time`, `_log_answer_summary`, and rewrite `answer()`**

In the import block (`agent/agent.py:8-11`), add `import time`:

```python
import os
import re
import json
import time
import logging
```

Add a new helper function immediately before `answer()` (i.e. right after `_attach_narration`,
before `agent/agent.py:696`'s `def answer(...)`):

```python
def _log_answer_summary(question: str, classification: dict, result: dict, *,
                         classify_ms: int, total_ms: int,
                         fetch_ms: Optional[int] = None,
                         narrate_ms: Optional[int] = None) -> None:
    parts = [f'question="{question[:80]}"', f"intent={classification.get('intent')}"]
    if classification.get("stat_type"):
        parts.append(f"stat_type={classification['stat_type']}")
    parts.append(f"source={result.get('source')}")
    if "retries" in result:
        parts.append(f"retries={result['retries']}")
    parts.append(f"classify_ms={classify_ms}")
    if fetch_ms is not None:
        parts.append(f"fetch_ms={fetch_ms}")
    if narrate_ms is not None:
        parts.append(f"narrate_ms={narrate_ms}")
    parts.append(f"total_ms={total_ms}")
    parts.append(f"error={result.get('error')}")
    logger.info("answer " + " ".join(parts))
```

Replace the entire body of `answer()` (`agent/agent.py:696-758`, from `def answer(` through the
end of the SQL retry loop):

```python
def answer(question: str, verbose: bool = False, max_retries: int = 2, narrate: bool = True,
           default_username: Optional[str] = None) -> dict:
    """
    Returns {sql, rows, error, retries, source, live_meta, narration}.
    error is None on success, a string on failure after all retries are exhausted.
    retries is the number of retry attempts used (0 = succeeded on the first try).
    source is "sql" (default, historical dataset), "live" (a specific player's live stats),
    "replay_match_history" (locally ingested replay data), or "out_of_scope".
    live_meta is only present when source == "live".
    narration is only present on sql/live results that returned rows without an error:
    a 1-3 sentence coach-voice prose answer, or None when narration failed (consumers
    fall back to rendering the raw rows). Pass narrate=False to skip narration entirely
    (no "narration" key at all) -- for callers like the eval runners that never read it
    and would otherwise pay for a discarded ask_model() call on every case.
    default_username is the chat UI's signed-in gamertag; only consulted when a live_player
    question names nobody -- deterministic backfill, no prompt changes.

    Logs one INFO "answer ..." summary line per call (intent, source, retries, per-phase
    timing) right before returning -- see docs/superpowers/specs/2026-07-11-logging-design.md.
    """
    start = time.monotonic()
    classification = classify_intent(question)
    classify_ms = round((time.monotonic() - start) * 1000)

    if (
        classification["intent"] == "live_player"
        and not classification.get("usernames")
        and default_username
    ):
        classification["usernames"] = [default_username]

    if classification["intent"] == "out_of_scope":
        if verbose:
            print(f"\n[routed to OUT OF SCOPE] {classification}\n")
        result = {
            "sql": None, "rows": [], "retries": 0, "source": "out_of_scope",
            "error": "That's outside what I can help with — I only answer questions about "
                     "Rainbow Six Siege stats, operators, weapons, maps, and players.",
        }
        _log_answer_summary(question, classification, result, classify_ms=classify_ms,
                             total_ms=round((time.monotonic() - start) * 1000))
        return result

    if classification["intent"] == "live_player":
        if verbose:
            print(f"\n[routed to LIVE player lookup] {classification}\n")
        fetch_start = time.monotonic()
        if classification.get("stat_type") == "evaluation":
            result = answer_evaluation(question, classification)
            fetch_ms = round((time.monotonic() - fetch_start) * 1000)
            _log_answer_summary(question, classification, result, classify_ms=classify_ms,
                                 fetch_ms=fetch_ms,
                                 total_ms=round((time.monotonic() - start) * 1000))
            return result
        if classification.get("stat_type") == "match_history":
            match_result = answer_match_history(question, classification)
            fetch_ms = round((time.monotonic() - fetch_start) * 1000)
            narrate_ms = None
            if narrate:
                narrate_start = time.monotonic()
                match_result = _attach_narration(question, match_result)
                narrate_ms = round((time.monotonic() - narrate_start) * 1000)
            _log_answer_summary(question, classification, match_result, classify_ms=classify_ms,
                                 fetch_ms=fetch_ms, narrate_ms=narrate_ms,
                                 total_ms=round((time.monotonic() - start) * 1000))
            return match_result
        live_result = answer_live(question, classification)
        fetch_ms = round((time.monotonic() - fetch_start) * 1000)
        narrate_ms = None
        if narrate:
            narrate_start = time.monotonic()
            live_result = _attach_narration(question, live_result)
            narrate_ms = round((time.monotonic() - narrate_start) * 1000)
        _log_answer_summary(question, classification, live_result, classify_ms=classify_ms,
                             fetch_ms=fetch_ms, narrate_ms=narrate_ms,
                             total_ms=round((time.monotonic() - start) * 1000))
        return live_result

    schema = get_schema_context(question)
    prompt = f"{schema}\n\nQuestion: {question}"
    generated_sql = extract_sql(ask_model(prompt, system=SYSTEM_PROMPT))

    fetch_start = time.monotonic()
    for attempt in range(max_retries + 1):
        if verbose:
            print(f"\n[SQL attempt {attempt}]\n{generated_sql}\n")
        try:
            rows = run_query(generated_sql)
            fetch_ms = round((time.monotonic() - fetch_start) * 1000)
            sql_result = {"sql": generated_sql, "rows": rows, "error": None,
                          "retries": attempt, "source": "sql"}
            narrate_ms = None
            if narrate:
                narrate_start = time.monotonic()
                sql_result = _attach_narration(question, sql_result)
                narrate_ms = round((time.monotonic() - narrate_start) * 1000)
            _log_answer_summary(question, classification, sql_result, classify_ms=classify_ms,
                                 fetch_ms=fetch_ms, narrate_ms=narrate_ms,
                                 total_ms=round((time.monotonic() - start) * 1000))
            return sql_result
        except Exception as e:
            error = str(e)
            if attempt == max_retries:
                logger.exception("answer(): SQL generation failed after %d retries", attempt)
                fetch_ms = round((time.monotonic() - fetch_start) * 1000)
                error_result = {"sql": generated_sql, "rows": [], "error": error,
                                "retries": attempt, "source": "sql"}
                _log_answer_summary(question, classification, error_result,
                                     classify_ms=classify_ms, fetch_ms=fetch_ms,
                                     total_ms=round((time.monotonic() - start) * 1000))
                return error_result
            logger.warning("answer(): SQL attempt %d failed, retrying: %s", attempt, error)
            retry_prompt = build_retry_prompt(question, schema, generated_sql, error)
            generated_sql = extract_sql(ask_model(retry_prompt, system=SYSTEM_PROMPT))
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `../../../venv/Scripts/python.exe -m pytest tests/test_logging.py -v`
Expected: PASS (all tests so far)

- [ ] **Step 5: Run the full test suite**

Run: `../../../venv/Scripts/python.exe -m pytest tests/ -q`
Expected: all pass — this touches `answer()`, the most exercised function in the codebase, so
pay close attention to any existing test in `tests/test_agent_*.py` failing (would indicate an
accidental behavior change, not just a missing test).

- [ ] **Step 6: Commit**

```bash
git add agent/agent.py tests/test_logging.py
git commit -m "feat(agent): log SQL retry loop, add per-answer() timing summary line (#25)"
```

---

### Task 3: Instrument `agent/replay_ingest.py` (5 swallow points)

**Files:**
- Modify: `agent/replay_ingest.py`
- Test: `tests/test_logging.py` (append)

**Interfaces:**
- Consumes: none new
- Produces: `logger` module-level in `replay_ingest.py` (new)

- [ ] **Step 1: Write the failing test**

Append to `tests/test_logging.py` (add `import replay_ingest` to the top import block):

```python
import replay_ingest
```

Append at the end of the file:

```python
# --- replay_ingest.py ---------------------------------------------------------

def test_get_coaching_signals_logs_exception_on_db_error(caplog, monkeypatch):
    def raise_db_error():
        raise Exception("DB down")
    monkeypatch.setattr(replay_ingest, "get_conn", raise_db_error)

    with caplog.at_level(logging.ERROR):
        result = replay_ingest.get_coaching_signals("AnyUser")

    assert result is None
    assert any("get_coaching_signals" in r.message for r in caplog.records)
    assert any(r.levelno == logging.ERROR for r in caplog.records)
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `../../../venv/Scripts/python.exe -m pytest tests/test_logging.py::test_get_coaching_signals_logs_exception_on_db_error -v`
Expected: FAIL

- [ ] **Step 3: Add `logging` import/logger and instrument the 5 sites**

Replace the top of `agent/replay_ingest.py` (lines 1-19):

```python
"""
Match replay ingestion (Phase 3.5.5). derive_operator_round_stats()/derive_engagements() are
pure functions (no DB/API/LLM calls, mirrors evaluation.py's pattern) that turn one round's raw
r6data replay analysis into the specific metrics Siege Coach tracks over time (shot accuracy,
engagement first-shooter/winner). scan_match_folders()/plan_ingestion() are also pure. Everything
else in this file (get_conn, _ingest_one_folder, sync_replays, get_coaching_signals)
does real DB/filesystem/API work.
"""

import logging
import os
from collections import Counter
from pathlib import Path
from typing import Dict, List, Optional, Set

import psycopg2

import live_client

logger = logging.getLogger(__name__)

ENGAGEMENT_WINDOW_SECS = 5.0
```

`agent/replay_ingest.py:220-243` (`_ingest_one_folder`, the `except` tail) — replace:

```python
        conn.commit()
        return inserted
    except Exception:
        logger.exception("_ingest_one_folder failed for folder=%s match_id=%s",
                          folder.name, match_id)
        conn.rollback()
        cur.execute(
            """
            INSERT INTO ingested_replays (folder_name, status)
            VALUES (%s, 'failed')
            ON CONFLICT (folder_name) DO UPDATE
                SET status = EXCLUDED.status, match_id = NULL, processed_at = now()
            """,
            (folder.name,),
        )
        conn.commit()
        return 0
```

`agent/replay_ingest.py:258-263` (`_report` inner callback) — replace:

```python
    def _report(done, total, rounds):
        try:
            progress_cb({"matches_done": done, "matches_total": total,
                         "rounds_ingested": rounds})
        except Exception:
            logger.warning("sync_replays_with_progress: progress_cb raised, continuing", exc_info=True)
```

`agent/replay_ingest.py:300-303` (`sync_replays_with_progress`, top-level `except`) — replace:

```python
        finally:
            conn.close()
    except Exception:
        logger.exception("sync_replays_with_progress failed for replay_dir=%s", replay_dir_str)
```

`agent/replay_ingest.py:448-451` (`get_coaching_signals`, tail) — replace:

```python
        finally:
            conn.close()
    except Exception:
        logger.exception("get_coaching_signals failed for username=%s", username)
        return None
```

`agent/replay_ingest.py:509-512` (`get_match_history`, tail) — replace:

```python
        finally:
            conn.close()
    except Exception:
        logger.exception("get_match_history failed for username=%s n=%r mode=%r",
                          username, n, mode)
        return []
```

- [ ] **Step 4: Run the test to verify it passes**

Run: `../../../venv/Scripts/python.exe -m pytest tests/test_logging.py -v`
Expected: PASS (all tests so far)

- [ ] **Step 5: Run the full test suite**

Run: `../../../venv/Scripts/python.exe -m pytest tests/ -q`
Expected: all pass — pay attention to `tests/test_replay_ingest.py`, which exercises the real
local Postgres for several of these functions.

- [ ] **Step 6: Commit**

```bash
git add agent/replay_ingest.py tests/test_logging.py
git commit -m "feat(agent): log replay_ingest.py swallow points, replace print with logging (#25)"
```

---

### Task 4: Instrument `agent/server.py` (4 swallow points)

**Files:**
- Modify: `agent/server.py`
- Test: `tests/test_logging.py` (append)

**Interfaces:**
- Consumes: `logger` (added to `server.py` in Task 1, Step 6)

- [ ] **Step 1: Write the failing test**

Add `import server` and `from fastapi.testclient import TestClient` to the top import block of
`tests/test_logging.py`, then append at the end of the file:

```python
# --- server.py ----------------------------------------------------------------

def test_setup_logs_warning_on_gamertag_validation_failure(caplog, monkeypatch, tmp_path):
    def boom(u, p, s):
        raise RuntimeError("api down")
    monkeypatch.setattr(server.live_stats, "get_live_stats", boom)

    client = TestClient(server.app)
    with caplog.at_level(logging.WARNING):
        response = client.post("/api/setup", json={"gamertag": "x", "replay_dir": ""})

    assert response.status_code == 200
    assert response.json()["ok"] is False
    assert any("gamertag" in r.message.lower() for r in caplog.records)
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `../../../venv/Scripts/python.exe -m pytest tests/test_logging.py::test_setup_logs_warning_on_gamertag_validation_failure -v`
Expected: FAIL — no log record yet

- [ ] **Step 3: Instrument the 4 sites**

`agent/server.py` `/api/ask` (currently lines 44-51 pre-Task-1-edit; re-locate by searching for
`def ask(request: AskRequest)`) — replace:

```python
@app.post("/api/ask")
def ask(request: AskRequest) -> dict:
    try:
        history = [{"question": t.question, "answer": t.answer} for t in request.history]
        resolved_question = agent.resolve_followup(history, request.question)
        return agent.answer(resolved_question, default_username=request.gamertag)
    except Exception as e:
        logger.exception("/api/ask failed for question=%r", request.question)
        return {"error": str(e)}
```

`_run_ingestion` (search for `def _run_ingestion`) — replace:

```python
def _run_ingestion(replay_dir: str) -> None:
    def cb(progress: dict) -> None:
        with _INGEST_LOCK:
            _INGEST_STATE.update(progress)

    try:
        replay_ingest.sync_replays_with_progress(replay_dir, cb)  # documented never-raise
    except Exception:
        logger.exception("_run_ingestion failed for replay_dir=%s", replay_dir)
        with _INGEST_LOCK:
            _INGEST_STATE["state"] = "error"
        return
    with _INGEST_LOCK:
        _INGEST_STATE["state"] = "done"
```

`/api/setup` (search for `def setup(request: SetupRequest)`) — replace the two `try`/`except`
blocks inside it:

```python
    errors = {"gamertag": None, "replay_dir": None}

    try:
        if not replay_ingest.scan_match_folders(Path(request.replay_dir)):
            errors["replay_dir"] = FOLDER_ERROR
    except Exception:
        logger.warning("/api/setup: replay_dir validation failed for replay_dir=%r",
                       request.replay_dir, exc_info=True)
        errors["replay_dir"] = FOLDER_ERROR

    try:
        fetch = live_stats.get_live_stats(request.gamertag, request.platform, "stats")
        if fetch["error"] or not fetch["rows"]:
            errors["gamertag"] = GAMERTAG_ERROR
    except Exception:
        logger.warning("/api/setup: gamertag validation failed for gamertag=%r",
                       request.gamertag, exc_info=True)
        errors["gamertag"] = GAMERTAG_ERROR
```

- [ ] **Step 4: Run the test to verify it passes**

Run: `../../../venv/Scripts/python.exe -m pytest tests/test_logging.py -v`
Expected: PASS (all tests so far)

- [ ] **Step 5: Run the full test suite**

Run: `../../../venv/Scripts/python.exe -m pytest tests/ -q`
Expected: all pass, including `tests/test_server.py`'s existing exception/error-path tests.

- [ ] **Step 6: Commit**

```bash
git add agent/server.py tests/test_logging.py
git commit -m "feat(agent): log server.py swallow points (#25)"
```

---

### Task 5: Instrument `agent/router.py` (1 swallow point)

**Files:**
- Modify: `agent/router.py`
- Test: `tests/test_logging.py` (append)

- [ ] **Step 1: Write the failing test**

Append `import router` to the top import block of `tests/test_logging.py`, then append at the
end of the file:

```python
# --- router.py ------------------------------------------------------------

def test_classify_intent_logs_warning_on_unparseable_response(caplog):
    with patch.object(router, "ask_model", return_value="not json at all"):
        with caplog.at_level(logging.WARNING):
            result = router.classify_intent("What's my K/D?")

    assert result["intent"] == "historical"
    assert any("classify_intent" in r.message for r in caplog.records)
    assert any(r.levelno == logging.WARNING for r in caplog.records)
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `../../../venv/Scripts/python.exe -m pytest tests/test_logging.py::test_classify_intent_logs_warning_on_unparseable_response -v`
Expected: FAIL

- [ ] **Step 3: Add `logging` import/logger and instrument the site**

Replace the top of `agent/router.py` (lines 1-11):

```python
"""
Classifies a question as one of three intents: about the static historical dataset (Season 5
ranked dump + encyclopedia), about a specific live player's current stats (r6data API,
including first-person "my"/"I" questions about the asker's own account), or out of scope
entirely (not about Rainbow Six Siege data at all). Reuses ask_model() like every other LLM
call in this codebase -- never a separate Anthropic client.
"""

import json
import logging
import re
from model import ask_model

logger = logging.getLogger(__name__)
```

`agent/router.py:132-137` (`classify_intent`, the parse-failure branch) — replace:

```python
    raw = ask_model(question, system=CLASSIFY_SYSTEM_PROMPT)
    try:
        result = _extract_json(raw)
    except (json.JSONDecodeError, ValueError):
        logger.warning("classify_intent: model response failed to parse as JSON, "
                        "falling back to historical intent. raw=%r", raw)
        return {"intent": "historical", "usernames": [], "platform": None, "stat_type": None,
                "operator": None, "playlist": None, "match_count": None, "mode": None}
```

- [ ] **Step 4: Run the test to verify it passes**

Run: `../../../venv/Scripts/python.exe -m pytest tests/test_logging.py -v`
Expected: PASS (all tests so far)

- [ ] **Step 5: Run the full test suite**

Run: `../../../venv/Scripts/python.exe -m pytest tests/ -q`
Expected: all pass, including `tests/test_router.py`.

- [ ] **Step 6: Commit**

```bash
git add agent/router.py tests/test_logging.py
git commit -m "feat(agent): log router.py swallow point (#25)"
```

---

### Task 6: Instrument `agent/live_stats.py` (3 swallow points)

**Files:**
- Modify: `agent/live_stats.py`
- Test: `tests/test_logging.py` (append)

- [ ] **Step 1: Write the failing test**

Append `import live_stats` and `import live_client` to the top import block of
`tests/test_logging.py`, then append at the end of the file:

```python
# --- live_stats.py --------------------------------------------------------

def test_get_live_stats_logs_exception_on_api_error(caplog, monkeypatch):
    monkeypatch.setattr(live_stats, "_get_cached", lambda u, p, s: None)
    monkeypatch.setattr(live_stats.live_budget, "can_make_call", lambda: True)
    monkeypatch.setattr(live_stats.live_budget, "record_calls", lambda n: None)

    def raise_api_error(u, p):
        raise live_client.R6DataAPIError(500, "server error")
    monkeypatch.setitem(live_stats.FETCHERS, "account_info", raise_api_error)

    with caplog.at_level(logging.ERROR):
        result = live_stats.get_live_stats("SomePlayer", "uplay", "account_info")

    assert result["error"] is not None
    assert any("get_live_stats" in r.message for r in caplog.records)
    assert any(r.levelno == logging.ERROR for r in caplog.records)
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `../../../venv/Scripts/python.exe -m pytest tests/test_logging.py::test_get_live_stats_logs_exception_on_api_error -v`
Expected: FAIL

- [ ] **Step 3: Add `logging` import/logger and instrument the 3 sites**

Replace the top of `agent/live_stats.py` (lines 1-22):

```python
"""
Orchestrates a live player-stats lookup: check the cache, check the rate-limit budget,
call the r6data API if needed, update the cache, and normalize the raw JSON into flat
rows consistent with the SQL path's row-of-dicts convention.

This is the only place that decides whether a real API call happens -- live_client.py
just makes the call, live_budget.py just tracks usage, this module wires them together.
"""

import logging
import os
from datetime import datetime, timedelta, timezone
from typing import List, Dict, Optional
import psycopg2
import psycopg2.extras
from dotenv import load_dotenv

import live_client
import live_budget

load_dotenv()

logger = logging.getLogger(__name__)

TTL_HOURS = int(os.getenv("LIVE_STATS_TTL_HOURS", "24"))
```

`agent/live_stats.py:215-232` (`get_live_stats`, the three `except` branches) — replace:

```python
    try:
        raw_json = FETCHERS[stat_type](username, platform)
    except live_client.PlayerNotFoundError as e:
        logger.warning("get_live_stats: player not found username=%s platform=%s",
                       username, platform)
        live_budget.record_calls(1)  # confirmed: even not-found responses consume quota
        return {"rows": [], "cache_hit": False, "stale": False, "fetched_at": None, "error": str(e)}
    except live_client.R6DataAPIError as e:
        logger.exception("get_live_stats: r6data API error for username=%s platform=%s "
                         "stat_type=%s", username, platform, stat_type)
        if e.status_code != 0:
            live_budget.record_calls(1)  # got a real response from their gateway, so it counted
        if cached:
            return {
                "rows": normalize_live_rows(stat_type, cached["raw_json"]),
                "cache_hit": True, "stale": True,
                "fetched_at": cached["fetched_at"].isoformat(),
                "error": f"r6data API error, showing last cached result: {e}",
            }
        return {"rows": [], "cache_hit": False, "stale": False, "fetched_at": None, "error": str(e)}
    except live_client.R6DataAuthError as e:
        logger.exception("get_live_stats: r6data auth error for username=%s platform=%s",
                         username, platform)
        return {"rows": [], "cache_hit": False, "stale": False, "fetched_at": None, "error": str(e)}
```

- [ ] **Step 4: Run the test to verify it passes**

Run: `../../../venv/Scripts/python.exe -m pytest tests/test_logging.py -v`
Expected: PASS (all tests so far)

- [ ] **Step 5: Run the full test suite**

Run: `../../../venv/Scripts/python.exe -m pytest tests/ -q`
Expected: all pass, including `tests/test_live_stats.py`.

- [ ] **Step 6: Commit**

```bash
git add agent/live_stats.py tests/test_logging.py
git commit -m "feat(agent): log live_stats.py swallow points (#25)"
```

---

### Task 7: Instrument `agent/live_client.py` (2 swallow points)

**Files:**
- Modify: `agent/live_client.py`
- Test: `tests/test_logging.py` (append)

- [ ] **Step 1: Write the failing test**

Append at the end of `tests/test_logging.py` (no new top-level import needed — `live_client` is
already imported by Task 6):

```python
# --- live_client.py --------------------------------------------------------

def test_request_logs_exception_on_network_error(caplog, monkeypatch):
    monkeypatch.setenv("R6DATA_API_KEY", "fake-key")

    def raise_network_error(*args, **kwargs):
        import requests
        raise requests.RequestException("connection refused")
    monkeypatch.setattr(live_client.requests, "get", raise_network_error)

    with caplog.at_level(logging.ERROR):
        with pytest.raises(live_client.R6DataAPIError):
            live_client._request({"type": "accountInfo"})

    assert any("_request" in r.message for r in caplog.records)
    assert any(r.levelno == logging.ERROR for r in caplog.records)
```

Add `import pytest` to the top import block of `tests/test_logging.py` if not already present.

- [ ] **Step 2: Run the test to verify it fails**

Run: `../../../venv/Scripts/python.exe -m pytest tests/test_logging.py::test_request_logs_exception_on_network_error -v`
Expected: FAIL

- [ ] **Step 3: Add `logging` import/logger and instrument the 2 sites**

Replace the top of `agent/live_client.py` (lines 1-19):

```python
"""
Raw HTTP transport to the r6data live stats API. This is the only place in the codebase
that makes real network calls to r6data -- mirrors model.py's role as the single door to
the Anthropic API. Has no knowledge of caching or budget tracking; every call made here is
a real, quota-consuming request (confirmed: even error responses decrement the API's own
rate-limit counters, so callers must account for failed attempts too, not just successes).
"""

import logging
import os
import json
import requests
from pathlib import Path
from typing import List
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

BASE_URL = "https://api.r6data.com/api/stats"
REPLAY_UPLOAD_URL = "https://r6data.com/api/replays/api/upload"
```

`agent/live_client.py:57-63` (`_request`, the `except`) — replace:

```python
def _request(params: dict) -> dict:
    headers = {"api-key": _get_api_key()}
    try:
        r = requests.get(BASE_URL, headers=headers, params=params, timeout=15)
    except requests.RequestException as e:
        logger.exception("_request failed for params=%r", params)
        raise R6DataAPIError(0, str(e))
```

`agent/live_client.py:115-118` (`upload_replay`, the inner `except`) — replace:

```python
        try:
            r = requests.post(REPLAY_UPLOAD_URL, headers=headers, files=files, timeout=60)
        except requests.RequestException as e:
            logger.exception("upload_replay failed for %d file(s)", len(file_paths))
            raise R6DataAPIError(0, str(e))
```

- [ ] **Step 4: Run the test to verify it passes**

Run: `../../../venv/Scripts/python.exe -m pytest tests/test_logging.py -v`
Expected: PASS (all tests, including the full new file)

- [ ] **Step 5: Run the full test suite**

Run: `../../../venv/Scripts/python.exe -m pytest tests/ -q`
Expected: all pass.

- [ ] **Step 6: Commit**

```bash
git add agent/live_client.py tests/test_logging.py
git commit -m "feat(agent): log live_client.py swallow points (#25)"
```

---

### Task 8: Full regression, CHANGELOG, final review polish

**Files:**
- Modify: `CHANGELOG.md`
- No code changes expected in this task unless the regression run surfaces something.

- [ ] **Step 1: Run the full pytest suite**

Run: `../../../venv/Scripts/python.exe -m pytest tests/ -q`
Expected: all pass (206 original + 10 new from `tests/test_logging.py` — 2 logging_config +
1 agent.py + 2 answer()-summary + 1 replay_ingest.py + 1 server.py + 1 router.py + 1
live_stats.py + 1 live_client.py = 216 total; a slightly different count is fine if a task
needed an extra assertion-only helper, but should be within a test or two of 216).

- [ ] **Step 2: Run all three eval suites**

Run each from the `agent/` directory (they resolve relative paths from there):

```bash
cd agent
../../../../venv/Scripts/python.exe ../eval/run_eval.py
../../../../venv/Scripts/python.exe ../eval/run_live_smoke.py
../../../../venv/Scripts/python.exe ../eval/run_api_eval.py
cd ..
```

Expected: historical 49/49, live smoke 33/33 (without `--live`), API 7/7 — unchanged from
pre-change baseline, proving zero behavior change.

- [ ] **Step 3: Spot-check real log output**

Run one CLI question and confirm the INFO summary line and `LOG_LEVEL` env var both work:

```bash
cd agent
../../../../venv/Scripts/python.exe agent.py "What operator has the highest win rate?"
cd ..
```

Expected: stderr shows a line like `... INFO agent: answer question="..." intent=historical
source=sql retries=0 classify_ms=... fetch_ms=... total_ms=... error=None` in addition to the
CLI's normal stdout output.

- [ ] **Step 4: Write the CHANGELOG entry**

Read the current top of `CHANGELOG.md` first to match its exact section-header style and to
confirm the next version number (v3.25 was SQL guardrails; this is the version after it — check
`CHANGELOG.md`'s top entry to get the exact number, do not assume). Add a new top section
following the same structure as the v3.25 entry (test counts, "What changed", "Why").

- [ ] **Step 5: Commit**

```bash
git add CHANGELOG.md
git commit -m "test(eval): full regression + CHANGELOG for backend logging (#25)"
```

---

## Self-Review Notes (completed during plan authoring)

- **Spec coverage:** Section 1 (setup) → Task 1. Section 2 (21 swallow sites across 6 modules)
  → Tasks 2-7, one task per module, matching the spec's per-module tables exactly (line numbers
  verified against the actual worktree files, not assumed from the spec). Section 3 (`answer()`
  summary line) → Task 2 Part B. Section 4 (testing) → one `tests/test_logging.py` file built
  incrementally across all 8 tasks, representative coverage (not per-site) as specified.
- **Placeholder scan:** no TBD/placeholder content remains; every code block is complete and
  directly usable.
- **Type consistency:** `_log_answer_summary`'s signature (`classify_ms`, `fetch_ms=None`,
  `narrate_ms=None`, `total_ms` — all `int`) is used identically at all 6 call sites within the
  rewritten `answer()` in Task 2 Part B.
