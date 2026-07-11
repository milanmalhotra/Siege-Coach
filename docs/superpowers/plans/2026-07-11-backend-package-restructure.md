# Backend Package Restructure (#26, #28, #30) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn `agent/` into a real installable Python package `siege_coach_backend/` organized
into `agents/` (answer paths), `clients/` (external API gateways), `data/` (Postgres access),
`domain/` (pure computation), and `config/`; rename `frontend/` → `siege_coach_frontend/`;
consolidate 9 duplicated `get_conn()` definitions; mirror the new layout in `tests/`. Zero
behavior change throughout.

**Architecture:** Staged migration, never a big-bang rewrite. Task 1 does the minimum to make
`siege_coach_backend` an installed, importable package with a **flat** internal layout (files
keep their current names, just moved under the new package) — this is the single highest-risk
step (touches every import site in the repo) and every later task builds on a working baseline.
Tasks 2-9 relocate/rename individual modules into their final subpackages one at a time. Tasks
10-14 split `agent.py` into `agents/*.py` + `dispatch.py` + `cli.py`. Tasks 15-17 handle the test
mirror, fixture move, and `db/`/`eval/`/dev-script/docs updates. Task 18 is full regression +
CHANGELOG.

**Tech Stack:** Python stdlib + existing dependencies (`requirements.txt`, unchanged). New:
`pyproject.toml` (setuptools, editable install) — packaging only, no new runtime dependency.

## Global Constraints

- **Zero behavior change.** Every function keeps its exact signature, body, and return value.
  Only file location, module path, and import statements change. If a step's instructions ever
  seem to require changing logic, stop and treat that as a plan defect, not something to improve
  along the way.
- **Absolute imports only, everywhere**, e.g. `from siege_coach_backend.clients.anthropic_client
  import ask_model`. No relative imports (`from .foo import bar`), even for intra-package
  references — consistency over brevity, per the spec.
- **Methodology for "move this code" steps:** when a step says "move lines A-B of file X to file
  Y verbatim," read the cited lines from the current file with the Read tool and transplant them
  unedited (aside from the import-block changes the step spells out) — do not retype, paraphrase,
  or "clean up" the moved code. This plan cites exact current line numbers captured during
  planning; if a cited range is off by a line or two by the time you reach a task (an earlier
  task in this same plan may have shifted something), use the cited function/constant names to
  relocate the correct block, not blind trust in the line numbers.
- **Run the focused test for what you're changing while iterating; run the full suite once
  before committing**, not after every edit. A working directory with a botched import fails
  loudly (`ImportError`/`ModuleNotFoundError`) — treat any import error as a signal to fix, never
  to route around with a `sys.path` hack or `try/except ImportError`.
- **Working directory for every command:** the repo root of this worktree. Python interpreter:
  `../../../venv/Scripts/python.exe` (relative to the worktree root) — the system `python` is a
  broken 3.8 install.
- Reference spec: `docs/superpowers/specs/2026-07-11-backend-package-restructure-design.md`.
- **`git mv` for every rename**, not delete+recreate — preserves history/blame and is how the
  plan's diffs are meant to read in review.

---

### Task 1: `pyproject.toml` + flat package rename (`agent/` → `siege_coach_backend/`, `frontend/` → `siege_coach_frontend/`)

**Files:**
- Create: `pyproject.toml`, `siege_coach_backend/__init__.py`
- Rename (via `git mv`, flat — no internal file moves yet): `agent/*.py` → `siege_coach_backend/*.py` (same filenames), `frontend/` → `siege_coach_frontend/`
- Modify: every file listed in Step 3's import table below, `tests/conftest.py`, `eval/run_eval.py`, `eval/run_live_smoke.py`, `eval/capture_live_fixtures.py`, `eval/run_api_eval.py`, `db/load.py`, `db/backfill_engagement_outcomes.py`, `db/backfill_map_ids.py`, `db/load_encyclopedia_from_api.py`

**Interfaces:**
- Produces: `siege_coach_backend` importable from any cwd after `pip install -e .` — every later
  task depends on this working.

- [ ] **Step 1: Rename the directories**

```bash
git mv agent siege_coach_backend
git mv frontend siege_coach_frontend
```

- [ ] **Step 2: Create `pyproject.toml` and the package `__init__.py`**

`pyproject.toml` (repo root):

```toml
[build-system]
requires = ["setuptools>=68"]
build-backend = "setuptools.build_meta"

[project]
name = "siege-coach-backend"
version = "0.1.0"
requires-python = ">=3.10"

[tool.setuptools.packages.find]
include = ["siege_coach_backend*"]
```

`siege_coach_backend/__init__.py`: empty file (just makes the directory a package).

- [ ] **Step 3: Update every import site to the new package path**

For every `import X` → `import siege_coach_backend.X as X`, and every `from X import Y, Z` →
`from siege_coach_backend.X import Y, Z`, per this exact table (X is the module's current flat
name, unchanged in this task — only the package prefix is added):

| File | Old import line(s) | New import line(s) |
|---|---|---|
| `siege_coach_backend/agent.py` | `from model import ask_model` | `from siege_coach_backend.model import ask_model` |
| | `from schema_context import get_schema_context` | `from siege_coach_backend.schema_context import get_schema_context` |
| | `from router import classify_intent` | `from siege_coach_backend.router import classify_intent` |
| | `from live_stats import get_live_stats` | `from siege_coach_backend.live_stats import get_live_stats` |
| | `from replay_ingest import get_coaching_signals, get_match_history, get_match_detail` | `from siege_coach_backend.replay_ingest import get_coaching_signals, get_match_history, get_match_detail` |
| | `import evaluation` | `import siege_coach_backend.evaluation as evaluation` |
| | `import replay_ingest` | `import siege_coach_backend.replay_ingest as replay_ingest` |
| | `import logging_config` | `import siege_coach_backend.logging_config as logging_config` |
| `siege_coach_backend/live_stats.py` | `import live_client` | `import siege_coach_backend.live_client as live_client` |
| | `import live_budget` | `import siege_coach_backend.live_budget as live_budget` |
| `siege_coach_backend/replay_ingest.py` | `import live_client` | `import siege_coach_backend.live_client as live_client` |
| `siege_coach_backend/router.py` | `from model import ask_model` | `from siege_coach_backend.model import ask_model` |
| `siege_coach_backend/server.py` | `import agent` | `import siege_coach_backend.agent as agent` |
| | `import live_stats` | `import siege_coach_backend.live_stats as live_stats` |
| | `import replay_ingest` | `import siege_coach_backend.replay_ingest as replay_ingest` |
| | `import logging_config` | `import siege_coach_backend.logging_config as logging_config` |
| `tests/test_agent_default_username.py`, `test_agent_evaluation.py`, `test_agent_guardrails.py`, `test_agent_match_history.py`, `test_agent_narrate_rows.py`, `test_agent_resolve_followup.py`, `test_agent_season_playlist.py` | `import agent` | `import siege_coach_backend.agent as agent` |
| `tests/test_evaluation.py` | `import evaluation` | `import siege_coach_backend.evaluation as evaluation` |
| `tests/test_live_stats.py` | `import live_stats` | `import siege_coach_backend.live_stats as live_stats` |
| `tests/test_logging.py` | `import logging_config` / `import agent` / `import replay_ingest` / `import router` / `import server` / `import live_stats` / `import live_client` | prefix each with `siege_coach_backend.` (as `import siege_coach_backend.logging_config as logging_config`, etc.) |
| `tests/test_model.py` | `import model` | `import siege_coach_backend.model as model` |
| `tests/test_replay_ingest.py` | `import replay_ingest` | `import siege_coach_backend.replay_ingest as replay_ingest` |
| `tests/test_router.py` | `import router` | `import siege_coach_backend.router as router` |
| `tests/test_server.py` | `import server` | `import siege_coach_backend.server as server` |
| `eval/capture_live_fixtures.py` | `import live_client` (after its `sys.path.insert`) | delete the `sys.path.insert(0, str(ROOT / "agent"))` line; `import siege_coach_backend.live_client as live_client` |
| `eval/run_api_eval.py` | `import server` / `import live_client` / `import live_stats` (after its `sys.path.insert`) | delete the `sys.path.insert` line; prefix each with `siege_coach_backend.` |
| `eval/run_eval.py` (inside `run_eval()`, ~line 99-101) | `sys.path.insert(0, str(ROOT / "agent"))` then `from agent import answer` | delete the `sys.path.insert` line; `from siege_coach_backend.agent import answer` |
| `eval/run_live_smoke.py` (three call sites, ~lines 244-246, 268-269, 328-330) | each `sys.path.insert(0, str(ROOT / "agent"))` + following `import live_client`/`import live_stats`/`from agent import answer` | delete each `sys.path.insert` line; prefix each subsequent import with `siege_coach_backend.` |
| `db/backfill_engagement_outcomes.py` | `from load import get_conn` | unchanged in this task (still imports the local `db/load.py`, which is untouched here — Task 5 handles connection consolidation) |
| `db/backfill_map_ids.py`, `db/load_encyclopedia_from_api.py` | `from load import ...` | unchanged in this task |

`tests/conftest.py`: delete both `sys.path.insert` lines entirely — replace the file's contents
with just a module docstring or leave it empty (pytest tolerates an empty `conftest.py`; keep it
as a zero-byte placeholder file, since later tasks will add per-subdirectory `conftest.py` files
for `tests/db/` and `tests/eval/`).

- [ ] **Step 4: Install the package and run the full test suite**

```bash
../../../venv/Scripts/python.exe -m pip install -e .
../../../venv/Scripts/python.exe -m pytest tests/ -q
```

Expected: `pip install -e .` succeeds with no errors; all 249 tests pass (same count as the
pre-restructure baseline — this task is purely mechanical).

- [ ] **Step 5: Manual entrypoint spot-check**

```bash
cd siege_coach_backend && ../../../../venv/Scripts/python.exe agent.py "What operator has the highest win rate?" && cd ..
```

Expected: a real answer prints (proves `siege_coach_backend/agent.py` still runs standalone via
its unchanged `if __name__ == "__main__": main()` guard — this will change in Task 15 once
`main()` moves to `cli.py`, this is just confirming nothing broke yet).

- [ ] **Step 6: Commit**

```bash
git add -A
git commit -m "feat: rename agent/ -> siege_coach_backend/, frontend/ -> siege_coach_frontend/, make backend an installable package (#26)"
```

---

### Task 2: Move `logging_config.py` → `config/logging_config.py`

**Files:**
- Create: `siege_coach_backend/config/__init__.py`
- Rename: `siege_coach_backend/logging_config.py` → `siege_coach_backend/config/logging_config.py`
- Modify: `siege_coach_backend/agent.py`, `siege_coach_backend/server.py`, `tests/test_logging.py`

- [ ] **Step 1: Move the file**

```bash
mkdir -p siege_coach_backend/config
git mv siege_coach_backend/logging_config.py siege_coach_backend/config/logging_config.py
```

Create `siege_coach_backend/config/__init__.py` (empty).

- [ ] **Step 2: Update the 3 import sites**

`siege_coach_backend/agent.py`: `import siege_coach_backend.logging_config as logging_config` →
`import siege_coach_backend.config.logging_config as logging_config`

`siege_coach_backend/server.py`: same substitution.

`tests/test_logging.py`: same substitution.

- [ ] **Step 3: Run the full test suite**

```bash
../../../venv/Scripts/python.exe -m pytest tests/ -q
```

Expected: all 249 tests pass.

- [ ] **Step 4: Commit**

```bash
git add -A
git commit -m "refactor: move logging_config.py into siege_coach_backend/config/ (#26)"
```

---

### Task 3: Move `model.py` → `clients/anthropic_client.py`

**Files:**
- Create: `siege_coach_backend/clients/__init__.py`
- Rename: `siege_coach_backend/model.py` → `siege_coach_backend/clients/anthropic_client.py`
- Modify: `siege_coach_backend/agent.py`, `siege_coach_backend/router.py`, `tests/test_model.py` (also rename this test file)

- [ ] **Step 1: Move the file**

```bash
mkdir -p siege_coach_backend/clients
git mv siege_coach_backend/model.py siege_coach_backend/clients/anthropic_client.py
```

Create `siege_coach_backend/clients/__init__.py` (empty).

- [ ] **Step 2: Update the 2 runtime import sites**

`siege_coach_backend/agent.py`: `from siege_coach_backend.model import ask_model` →
`from siege_coach_backend.clients.anthropic_client import ask_model`

`siege_coach_backend/router.py`: same substitution.

- [ ] **Step 3: Move and update the test file**

```bash
mkdir -p tests/clients
git mv tests/test_model.py tests/clients/test_anthropic_client.py
```

In `tests/clients/test_anthropic_client.py`: `import siege_coach_backend.model as model` →
`import siege_coach_backend.clients.anthropic_client as model` (keep the local alias `model` so
the rest of the test file's `model.xxx` references don't all need renaming too — that's a
cosmetic follow-up, not required for this task).

- [ ] **Step 4: Run the full test suite**

```bash
../../../venv/Scripts/python.exe -m pytest tests/ -q
```

Expected: all 249 tests pass, collected from the new `tests/clients/` location too (pytest
discovers test files recursively by default, no config change needed).

- [ ] **Step 5: Commit**

```bash
git add -A
git commit -m "refactor: move model.py -> clients/anthropic_client.py (#26)"
```

---

### Task 4: Move `live_client.py` → `clients/r6data_client.py`

**Files:**
- Rename: `siege_coach_backend/live_client.py` → `siege_coach_backend/clients/r6data_client.py`
- Modify: `siege_coach_backend/live_stats.py`, `siege_coach_backend/replay_ingest.py`, `tests/test_logging.py`, `eval/capture_live_fixtures.py`, `eval/run_api_eval.py`, `eval/run_live_smoke.py`

- [ ] **Step 1: Move the file**

```bash
git mv siege_coach_backend/live_client.py siege_coach_backend/clients/r6data_client.py
```

- [ ] **Step 2: Update every import site**

| File | Old | New |
|---|---|---|
| `siege_coach_backend/live_stats.py` | `import siege_coach_backend.live_client as live_client` | `import siege_coach_backend.clients.r6data_client as live_client` |
| `siege_coach_backend/replay_ingest.py` | `import siege_coach_backend.live_client as live_client` | `import siege_coach_backend.clients.r6data_client as live_client` |
| `tests/test_logging.py` | `import siege_coach_backend.live_client as live_client` | `import siege_coach_backend.clients.r6data_client as live_client` |
| `eval/capture_live_fixtures.py` | `import siege_coach_backend.live_client as live_client` | `import siege_coach_backend.clients.r6data_client as live_client` |
| `eval/run_api_eval.py` | `import siege_coach_backend.live_client as live_client` | `import siege_coach_backend.clients.r6data_client as live_client` |
| `eval/run_live_smoke.py` (2 sites: the `import live_client` after each of the first two `sys.path.insert`-removed spots from Task 1) | `import siege_coach_backend.live_client as live_client` | `import siege_coach_backend.clients.r6data_client as live_client` |

- [ ] **Step 3: Run the full test suite**

```bash
../../../venv/Scripts/python.exe -m pytest tests/ -q
```

Expected: all 249 tests pass.

- [ ] **Step 4: Commit**

```bash
git add -A
git commit -m "refactor: move live_client.py -> clients/r6data_client.py (#26)"
```

---

### Task 5: Consolidate `get_conn()`/`get_agent_conn()` into `data/connection.py` (#28)

**Files:**
- Create: `siege_coach_backend/data/__init__.py`, `siege_coach_backend/data/connection.py`
- Modify: `siege_coach_backend/agent.py`, `siege_coach_backend/live_budget.py`, `siege_coach_backend/live_stats.py`, `siege_coach_backend/replay_ingest.py`, `siege_coach_backend/schema_context.py`, `db/load.py`, `eval/run_eval.py`, `eval/run_live_smoke.py`
- Test: `tests/agents/test_connection.py` (new — split out of `tests/test_agent_guardrails.py`)

**Interfaces:**
- Produces: `siege_coach_backend.data.connection.get_conn() -> psycopg2.connection`,
  `siege_coach_backend.data.connection.get_agent_conn() -> psycopg2.connection` — every other
  file's own `get_conn()` definition is deleted in favor of importing these.

- [ ] **Step 1: Create `siege_coach_backend/data/connection.py`**

```bash
mkdir -p siege_coach_backend/data
```

Create `siege_coach_backend/data/__init__.py` (empty).

Create `siege_coach_backend/data/connection.py`:

```python
"""Single source of truth for Postgres connections -- was 9 byte-identical get_conn()
copies scattered across agent/, db/, and eval/ (issue #28)."""
import logging
import os

import psycopg2

logger = logging.getLogger(__name__)


def get_conn():
    url = os.getenv("DATABASE_URL", "postgresql://localhost/siege_coach")
    return psycopg2.connect(url)


AGENT_CONN_OPTIONS = "-c statement_timeout=15000 -c default_transaction_read_only=on"
_warned_missing_agent_url = False


def get_agent_conn():
    """Connection used ONLY for LLM-generated SQL (issue #24). Connects as the
    SELECT-only role from AGENT_DATABASE_URL when configured (falls back to
    DATABASE_URL with a one-time warning so a fresh clone still works), and
    always applies a 15s statement timeout plus read-only transaction mode via
    connection options, so both are active before the first query runs. The
    session settings are only trustworthy because run_query() opens a fresh
    connection per statement and executes exactly one statement on it -- do
    not pool or reuse this connection."""
    global _warned_missing_agent_url
    url = os.getenv("AGENT_DATABASE_URL")
    if not url:
        if not _warned_missing_agent_url:
            logger.warning(
                "AGENT_DATABASE_URL is not set -- LLM-generated SQL is running "
                "without the read-only role (run db/setup_agent_role.py to add "
                "it); the statement timeout and read-only transaction mode "
                "still apply."
            )
            _warned_missing_agent_url = True
        url = os.getenv("DATABASE_URL", "postgresql://localhost/siege_coach")
    return psycopg2.connect(url, options=AGENT_CONN_OPTIONS)
```

This is a byte-for-byte copy of `agent.py`'s existing `get_conn()`/`get_agent_conn()` (the
richest of the 9 copies — the only one with `get_agent_conn()` and its logging), read from
`siege_coach_backend/agent.py` lines 172-204 to confirm before pasting (line numbers may have
drifted slightly from Tasks 1-4's edits to that file's import block).

- [ ] **Step 2: Delete the 8 other `get_conn()` copies and repoint their callers**

In `siege_coach_backend/agent.py`: delete the `get_conn()` function and the
`AGENT_CONN_OPTIONS`/`_warned_missing_agent_url`/`get_agent_conn()` block (the whole block
you just copied in Step 1). Add `from siege_coach_backend.data.connection import get_conn,
get_agent_conn` to the import block. Every existing call site (`get_conn()`, `get_agent_conn()`)
in `agent.py` stays textually identical — only the definition moves, not the calls.

In `siege_coach_backend/live_budget.py`: delete its `get_conn()` function (the one right after
the `SAFETY_FRACTION` constant). Add `from siege_coach_backend.data.connection import get_conn`
to the import block. `get_usage()`/`record_calls()`'s calls to `get_conn()` stay unchanged.

In `siege_coach_backend/live_stats.py`: delete its `get_conn()` function. Add
`from siege_coach_backend.data.connection import get_conn` to the import block.

In `siege_coach_backend/replay_ingest.py`: delete its `get_conn()` function. Add
`from siege_coach_backend.data.connection import get_conn` to the import block.

In `siege_coach_backend/schema_context.py`: delete its `_get_conn()` function (note the leading
underscore — this one's named differently, but it's the same body). Add
`from siege_coach_backend.data.connection import get_conn` to the import block, and rename every
call site from `_get_conn()` to `get_conn()` (there is one, inside `get_schema_context()`).

In `db/load.py`: delete its `get_conn()` function. Add
`from siege_coach_backend.data.connection import get_conn` to the import block.

In `eval/run_eval.py`: delete its `get_conn()` function. Add
`from siege_coach_backend.data.connection import get_conn` to the import block.

In `eval/run_live_smoke.py`: delete its `get_conn()` function. Add
`from siege_coach_backend.data.connection import get_conn` to the import block.

- [ ] **Step 3: Split the connection tests out of `test_agent_guardrails.py`**

Read `tests/test_agent_guardrails.py` in full. It has two groups of tests: SQL-validation
(`validate_generated_sql`, `run_query` wiring — stays put, will move again in Task 11) and
connection tests (`get_agent_conn`, `get_conn` — 5 tests: `test_agent_conn_uses_agent_url_with_
guardrail_options`, `test_agent_conn_falls_back_to_database_url_with_options`, `test_agent_conn_
fallback_warns_exactly_once`, `test_plain_get_conn_has_no_guardrail_options`, and whichever
others reference `agent.get_conn`/`agent.get_agent_conn`).

Create `tests/agents/__init__.py`-less plain directory `tests/agents/` (pytest doesn't need
`__init__.py` files; skip creating one, matching how `tests/` itself has none today) and move
just the connection-related test functions into a new `tests/agents/test_connection.py`,
importing `siege_coach_backend.data.connection as connection` instead of `agent`, and rewriting
each test's `agent.get_conn`/`agent.get_agent_conn`/`agent._warned_missing_agent_url` references
to `connection.get_conn`/`connection.get_agent_conn`/`connection._warned_missing_agent_url`.
Leave the SQL-validation tests in `tests/test_agent_guardrails.py` for now (Task 11 relocates
them to their final home).

- [ ] **Step 4: Run the full test suite**

```bash
../../../venv/Scripts/python.exe -m pytest tests/ -q
```

Expected: all 249 tests pass (same count — tests moved, none added/removed).

- [ ] **Step 5: Commit**

```bash
git add -A
git commit -m "refactor: consolidate 9 get_conn() copies into data/connection.py (#28)"
```

---

### Task 6: Move `live_stats.py`, `live_budget.py`, `schema_context.py` → `data/`

**Files:**
- Rename: `siege_coach_backend/live_stats.py` → `siege_coach_backend/data/live_stats.py`, `siege_coach_backend/live_budget.py` → `siege_coach_backend/data/live_budget.py`, `siege_coach_backend/schema_context.py` → `siege_coach_backend/data/schema_context.py`
- Modify: `siege_coach_backend/agent.py`, `siege_coach_backend/server.py`, `tests/test_logging.py`, `tests/clients/test_anthropic_client.py` (if it references live_stats — check), `eval/run_api_eval.py`, `eval/run_live_smoke.py`
- Rename test: `tests/test_live_stats.py` → `tests/data/test_live_stats.py`

- [ ] **Step 1: Move the files**

```bash
git mv siege_coach_backend/live_stats.py siege_coach_backend/data/live_stats.py
git mv siege_coach_backend/live_budget.py siege_coach_backend/data/live_budget.py
git mv siege_coach_backend/schema_context.py siege_coach_backend/data/schema_context.py
```

- [ ] **Step 2: Update every import site**

| File | Old | New |
|---|---|---|
| `siege_coach_backend/agent.py` | `from siege_coach_backend.live_stats import get_live_stats` | `from siege_coach_backend.data.live_stats import get_live_stats` |
| | `from siege_coach_backend.schema_context import get_schema_context` | `from siege_coach_backend.data.schema_context import get_schema_context` |
| `siege_coach_backend/server.py` | `import siege_coach_backend.live_stats as live_stats` | `import siege_coach_backend.data.live_stats as live_stats` |
| `siege_coach_backend/data/live_stats.py` | `import siege_coach_backend.live_budget as live_budget` | `import siege_coach_backend.data.live_budget as live_budget` |
| `tests/test_logging.py` | `import siege_coach_backend.live_stats as live_stats` | `import siege_coach_backend.data.live_stats as live_stats` |
| `eval/run_api_eval.py` | `import siege_coach_backend.live_stats as live_stats` | `import siege_coach_backend.data.live_stats as live_stats` |
| `eval/run_live_smoke.py` | `import siege_coach_backend.live_stats as live_stats` (in the one site that imports it) | `import siege_coach_backend.data.live_stats as live_stats` |

- [ ] **Step 3: Move the live_stats test file**

```bash
mkdir -p tests/data
git mv tests/test_live_stats.py tests/data/test_live_stats.py
```

Update its import: `import siege_coach_backend.live_stats as live_stats` →
`import siege_coach_backend.data.live_stats as live_stats`.

- [ ] **Step 4: Run the full test suite**

```bash
../../../venv/Scripts/python.exe -m pytest tests/ -q
```

Expected: all 249 tests pass.

- [ ] **Step 5: Commit**

```bash
git add -A
git commit -m "refactor: move live_stats.py, live_budget.py, schema_context.py -> data/ (#26)"
```

---

### Task 7: Move `replay_ingest.py` → `data/replay_ingest.py`

**Files:**
- Rename: `siege_coach_backend/replay_ingest.py` → `siege_coach_backend/data/replay_ingest.py`
- Modify: `siege_coach_backend/agent.py`, `siege_coach_backend/server.py`, `tests/test_logging.py`
- Rename test: `tests/test_replay_ingest.py` → `tests/data/test_replay_ingest.py`

- [ ] **Step 1: Move the file**

```bash
git mv siege_coach_backend/replay_ingest.py siege_coach_backend/data/replay_ingest.py
```

- [ ] **Step 2: Update every import site**

| File | Old | New |
|---|---|---|
| `siege_coach_backend/agent.py` | `from siege_coach_backend.replay_ingest import get_coaching_signals, get_match_history, get_match_detail` | `from siege_coach_backend.data.replay_ingest import get_coaching_signals, get_match_history, get_match_detail` |
| | `import siege_coach_backend.replay_ingest as replay_ingest` | `import siege_coach_backend.data.replay_ingest as replay_ingest` |
| `siege_coach_backend/server.py` | `import siege_coach_backend.replay_ingest as replay_ingest` | `import siege_coach_backend.data.replay_ingest as replay_ingest` |
| `tests/test_logging.py` | `import siege_coach_backend.replay_ingest as replay_ingest` | `import siege_coach_backend.data.replay_ingest as replay_ingest` |

- [ ] **Step 3: Move the test file**

```bash
git mv tests/test_replay_ingest.py tests/data/test_replay_ingest.py
```

Update its import: `import siege_coach_backend.replay_ingest as replay_ingest` →
`import siege_coach_backend.data.replay_ingest as replay_ingest`. This test file also references
the fixture at `os.path.join(os.path.dirname(__file__), "..", "_replay_response.json")` — since
this file just moved one directory deeper (`tests/` → `tests/data/`), change the relative path to
`os.path.join(os.path.dirname(__file__), "..", "..", "_replay_response.json")` for now (Task 15
moves the fixture itself to `tests/fixtures/` and fixes this path again, permanently).

- [ ] **Step 4: Run the full test suite**

```bash
../../../venv/Scripts/python.exe -m pytest tests/ -q
```

Expected: all 249 tests pass. `tests/data/test_replay_ingest.py` has real Postgres-backed tests
— pay attention if any of those specifically fail, that's a signal, not flakiness.

- [ ] **Step 5: Commit**

```bash
git add -A
git commit -m "refactor: move replay_ingest.py -> data/replay_ingest.py (#26)"
```

---

### Task 8: Move `evaluation.py` → `domain/impact_score.py`

**Files:**
- Create: `siege_coach_backend/domain/__init__.py`
- Rename: `siege_coach_backend/evaluation.py` → `siege_coach_backend/domain/impact_score.py`
- Modify: `siege_coach_backend/agent.py`, `tests/test_logging.py`
- Rename test: `tests/test_evaluation.py` → `tests/domain/test_impact_score.py`

- [ ] **Step 1: Move the file**

```bash
mkdir -p siege_coach_backend/domain
git mv siege_coach_backend/evaluation.py siege_coach_backend/domain/impact_score.py
```

Create `siege_coach_backend/domain/__init__.py` (empty).

- [ ] **Step 2: Update every import site**

`siege_coach_backend/agent.py`: `import siege_coach_backend.evaluation as evaluation` →
`import siege_coach_backend.domain.impact_score as evaluation` (keep the local alias `evaluation`
— every call site in `agent.py` already reads `evaluation.xxx`, this avoids touching dozens of
call sites for a cosmetic rename; renaming the alias to `impact_score` throughout is optional
polish, not required for this task).

`tests/test_logging.py`: check whether it references `evaluation` at all — if not, no change
needed there.

- [ ] **Step 3: Move the test file**

```bash
mkdir -p tests/domain
git mv tests/test_evaluation.py tests/domain/test_impact_score.py
```

Update its import: `import siege_coach_backend.evaluation as evaluation` →
`import siege_coach_backend.domain.impact_score as evaluation` (same alias-preservation reasoning
as Step 2).

- [ ] **Step 4: Run the full test suite**

```bash
../../../venv/Scripts/python.exe -m pytest tests/ -q
```

Expected: all 249 tests pass.

- [ ] **Step 5: Commit**

```bash
git add -A
git commit -m "refactor: move evaluation.py -> domain/impact_score.py (#26)"
```

---

### Task 9: Move `embed_schema.py` → `scripts/embed_schema.py`

**Files:**
- Rename: `siege_coach_backend/embed_schema.py` → `scripts/embed_schema.py`
- Modify: `scripts/embed_schema.py` (its own `get_conn()`)

**Interfaces:** none — confirmed in the design spec that no runtime module imports
`embed_schema.py`; only its own `__main__` usage and (per Task 1's table) no test currently
imports it directly by module path in a way this move breaks (`tests/test_logging.py`'s import
list from Task 1 does not include `embed_schema`).

- [ ] **Step 1: Move the file**

```bash
git mv siege_coach_backend/embed_schema.py scripts/embed_schema.py
```

- [ ] **Step 2: Update its connection import**

Read `scripts/embed_schema.py`. It currently defines its own `get_conn()` (byte-identical to the
others). Delete that function; add `from siege_coach_backend.data.connection import get_conn` to
its import block. This makes `scripts/embed_schema.py` depend on the installed
`siege_coach_backend` package rather than being fully standalone — that's expected and fine,
since `pip install -e .` is already a project setup step after Task 1.

- [ ] **Step 3: Verify it still runs (does not need real credentials to import-check)**

```bash
../../../venv/Scripts/python.exe -c "import ast; ast.parse(open('scripts/embed_schema.py').read())"
```

Expected: no syntax errors. (Not running it for real, since it would mutate the live
`schema_embeddings` table — a syntax/import check is sufficient here.)

Also run the full test suite to confirm nothing else broke:

```bash
../../../venv/Scripts/python.exe -m pytest tests/ -q
```

Expected: all 249 tests pass.

- [ ] **Step 4: Commit**

```bash
git add -A
git commit -m "refactor: move embed_schema.py to scripts/ (not part of the runtime package) (#26)"
```

---

### Task 10: Extract `agents/narration.py` from `agent.py`

**Files:**
- Create: `siege_coach_backend/agents/__init__.py`, `siege_coach_backend/agents/narration.py`
- Modify: `siege_coach_backend/agent.py`
- Rename test: `tests/test_agent_narrate_rows.py` → `tests/agents/test_narration.py`

**Interfaces:**
- Produces: `siege_coach_backend.agents.narration.narrate_rows(question: str, rows: List[Dict])
  -> Optional[str]`, `._attach_narration(question: str, result: dict) -> dict`,
  `._canonical(row: dict) -> str`, `.NARRATION_SYSTEM_PROMPT`, `.NARRATION_MAX_ROWS`,
  `.NARRATION_MAX_CHARS` — consumed by Tasks 12-14 (`agents/live.py`, `agents/match_detail.py`)
  and by whatever remains in `agent.py` (soon `dispatch.py`, Task 15).

- [ ] **Step 1: Create the file**

```bash
mkdir -p siege_coach_backend/agents
```

Create `siege_coach_backend/agents/__init__.py` (empty).

Read `siege_coach_backend/agent.py` in full to find the current line ranges (they've shifted
since the original exploration due to Tasks 1-9's import-block edits) for: the
`NARRATION_SYSTEM_PROMPT`/`NARRATION_MAX_ROWS`/`NARRATION_MAX_CHARS` constants, `_canonical()`,
`narrate_rows()`, and `_attach_narration()`.

Create `siege_coach_backend/agents/narration.py` with:
- A short module docstring: `"""Narration: turns already-fetched rows into coach-voice prose. Shared by every rows-returning agent (live, match_detail, sql)."""`
- `import json`, `import logging`
- `from typing import Dict, List, Optional`
- `from siege_coach_backend.clients.anthropic_client import ask_model`
- `logger = logging.getLogger(__name__)`
- The `NARRATION_SYSTEM_PROMPT`/`NARRATION_MAX_ROWS`/`NARRATION_MAX_CHARS` constants, copied verbatim from `agent.py`
- `_canonical()`, `narrate_rows()`, `_attach_narration()`, copied verbatim from `agent.py` (their bodies reference `_canonical` and the constants above by bare name — those references keep working since they're now all in the same file)

- [ ] **Step 2: Delete the moved code from `agent.py`, add the import**

Delete the `NARRATION_SYSTEM_PROMPT`/`NARRATION_MAX_ROWS`/`NARRATION_MAX_CHARS` constants,
`_canonical()`, `narrate_rows()`, and `_attach_narration()` from `agent.py`. Add
`from siege_coach_backend.agents.narration import narrate_rows, _attach_narration` to `agent.py`'s
import block (only these two are called from elsewhere in `agent.py` — `_canonical` is only used
internally by `narrate_rows`/`shape_live_rows`; check whether `shape_live_rows` — which is NOT
moving in this task, it moves in Task 12 — still needs `_canonical` locally. If it does, keep a
copy of `_canonical()` in `agent.py` too for now; Task 12 will resolve the duplication when
`shape_live_rows` moves to `agents/live.py`, since at that point both `narration.py` and `live.py`
having their own tiny `_canonical()` is fine — it's a 2-line pure function, not worth importing
across modules for).

- [ ] **Step 3: Move and update the test file**

```bash
git mv tests/test_agent_narrate_rows.py tests/agents/test_narration.py
```

Update its import from `import siege_coach_backend.agent as agent` to
`import siege_coach_backend.agents.narration as narration`, and rewrite every
`agent.narrate_rows`/`agent._attach_narration`/`agent._canonical` reference to
`narration.narrate_rows`/`narration._attach_narration`/`narration._canonical`.

- [ ] **Step 4: Run the full test suite**

```bash
../../../venv/Scripts/python.exe -m pytest tests/ -q
```

Expected: all 249 tests pass.

- [ ] **Step 5: Commit**

```bash
git add -A
git commit -m "refactor: extract agents/narration.py from agent.py (#30)"
```

---

### Task 11: Extract `agents/sql.py` from `agent.py`

**Files:**
- Create: `siege_coach_backend/agents/sql.py`
- Modify: `siege_coach_backend/agent.py`
- Rename test: SQL-validation portion of `tests/test_agent_guardrails.py` → `tests/agents/test_sql.py`

**Interfaces:**
- Produces: `siege_coach_backend.agents.sql.SYSTEM_PROMPT`, `.extract_sql(text: str) -> str`,
  `.validate_generated_sql(sql: str) -> None`, `.run_query(sql: str) -> List[Dict]`,
  `.build_retry_prompt(question, schema, failed_sql, error) -> str` — consumed by whatever
  remains in `agent.py` (Task 15's `dispatch.py`).

- [ ] **Step 1: Create the file**

Read `siege_coach_backend/agent.py` in full to find the current locations of: `SYSTEM_PROMPT`,
`extract_sql()`, `_ALLOWED_SQL_STARTS`, `validate_generated_sql()`, `run_query()`,
`build_retry_prompt()`.

Create `siege_coach_backend/agents/sql.py` with:
- Module docstring: `"""SQL/historical agent: generates, validates, and executes SQL against the historical dataset."""`
- Needed imports: `import logging`, `import re` (used by `extract_sql`), `from typing import Dict, List`
- `from siege_coach_backend.data.connection import get_agent_conn`
- `logger = logging.getLogger(__name__)`
- `SYSTEM_PROMPT`, `extract_sql()`, `_ALLOWED_SQL_STARTS`, `validate_generated_sql()`,
  `run_query()`, `build_retry_prompt()`, copied verbatim from `agent.py`. Note `run_query()`'s
  body calls `get_agent_conn()` — this now resolves via the import above instead of a local
  definition, since Task 5 already consolidated it.

- [ ] **Step 2: Delete the moved code from `agent.py`, add the import**

Delete `SYSTEM_PROMPT`, `extract_sql()`, `_ALLOWED_SQL_STARTS`, `validate_generated_sql()`,
`run_query()`, `build_retry_prompt()` from `agent.py`. Add
`from siege_coach_backend.agents.sql import extract_sql, validate_generated_sql, run_query,
build_retry_prompt, SYSTEM_PROMPT` to `agent.py`'s import block. Check `agent.py`'s remaining
`get_agent_conn`/`get_conn` imports (from Task 5) — `agent.py` itself no longer calls
`run_query()`'s internals directly, but confirm nothing else in the file still references
`get_agent_conn` before removing that import from `agent.py`'s own import list (it likely still
needs `get_conn`, just not necessarily `get_agent_conn` anymore — check before deleting either).

- [ ] **Step 3: Split and move the SQL-validation tests**

Read `tests/test_agent_guardrails.py` (it should now contain only the SQL-validation group,
since Task 5 already moved the connection tests out to `tests/agents/test_connection.py`).

```bash
git mv tests/test_agent_guardrails.py tests/agents/test_sql.py
```

Update its import from `import siege_coach_backend.agent as agent` to
`import siege_coach_backend.agents.sql as sql`, and rewrite every
`agent.validate_generated_sql`/`agent.run_query`/`agent.get_agent_conn` (if any remain — should
already be gone per Task 5) reference to `sql.validate_generated_sql`/`sql.run_query`. Any
`patch.object(agent, "get_agent_conn", ...)`-style mocks should now target
`patch.object(sql, "get_agent_conn", ...)`, since `sql.py` imports `get_agent_conn` by name into
its own namespace.

- [ ] **Step 4: Run the full test suite**

```bash
../../../venv/Scripts/python.exe -m pytest tests/ -q
```

Expected: all 249 tests pass.

- [ ] **Step 5: Commit**

```bash
git add -A
git commit -m "refactor: extract agents/sql.py from agent.py (#30)"
```

---

### Task 12: Extract `agents/live.py` from `agent.py`

**Files:**
- Create: `siege_coach_backend/agents/live.py`
- Modify: `siege_coach_backend/agent.py`
- Rename test: `tests/test_agent_season_playlist.py` → `tests/agents/test_live.py`

**Interfaces:**
- Produces: `siege_coach_backend.agents.live.SHAPE_SYSTEM_PROMPT`,
  `.shape_live_rows(question, rows) -> List[Dict]`, `.answer_live(question, classification) ->
  dict` — consumed by Task 15's `dispatch.py`.

- [ ] **Step 1: Create the file**

Read `siege_coach_backend/agent.py` in full to find the current locations of:
`SHAPE_SYSTEM_PROMPT`, `shape_live_rows()`, `answer_live()`, and confirm whether `_canonical()`
still lives locally in `agent.py` per Task 10's note (if so, it moves here too, since
`shape_live_rows` is its only remaining caller).

Create `siege_coach_backend/agents/live.py` with:
- Module docstring: `"""Live-stats agent: fetches and shapes a specific player's current live r6data stats."""`
- Needed imports: `import json`, `import logging`, `import re`, `from typing import Dict, List`
- `from siege_coach_backend.clients.anthropic_client import ask_model`
- `from siege_coach_backend.data.live_stats import get_live_stats`
- `from siege_coach_backend.agents.narration import _attach_narration` (used by `answer_live`'s
  narrate-and-return pattern — check the actual current body of `answer_live()` to confirm
  whether it calls `_attach_narration` directly or whether that only happens in `agent.py`'s
  `answer()` dispatcher; if the latter, skip this import — `answer_live()` just returns the raw
  result and narration is layered on by the caller)
- `logger = logging.getLogger(__name__)`
- `SHAPE_SYSTEM_PROMPT`, `_canonical()` (if applicable per above), `shape_live_rows()`,
  `answer_live()`, copied verbatim from `agent.py`

- [ ] **Step 2: Delete the moved code from `agent.py`, add the import**

Delete `SHAPE_SYSTEM_PROMPT`, `shape_live_rows()`, `answer_live()` (and `_canonical()` if it
moved) from `agent.py`. Add
`from siege_coach_backend.agents.live import shape_live_rows, answer_live` to `agent.py`'s import
block.

- [ ] **Step 3: Move and update the test file**

```bash
git mv tests/test_agent_season_playlist.py tests/agents/test_live.py
```

Update its import from `import siege_coach_backend.agent as agent` to
`import siege_coach_backend.agents.live as live`, and rewrite every `agent.answer_live` reference
to `live.answer_live`.

- [ ] **Step 4: Run the full test suite**

```bash
../../../venv/Scripts/python.exe -m pytest tests/ -q
```

Expected: all 249 tests pass.

- [ ] **Step 5: Commit**

```bash
git add -A
git commit -m "refactor: extract agents/live.py from agent.py (#30)"
```

---

### Task 13: Extract `agents/evaluation_flow.py` from `agent.py`

**Files:**
- Create: `siege_coach_backend/agents/evaluation_flow.py`
- Modify: `siege_coach_backend/agent.py`
- Rename test: `tests/test_agent_evaluation.py` → `tests/agents/test_evaluation_flow.py`

**Interfaces:**
- Produces: `siege_coach_backend.agents.evaluation_flow.answer_evaluation(question,
  classification) -> dict` — consumed by Task 15's `dispatch.py`. This is the single largest
  extraction in this plan (this block was ~200 lines in the original exploration read of
  `agent.py`, lines 150-456 covering keyword helpers through `answer_evaluation`).

- [ ] **Step 1: Create the file**

Read `siege_coach_backend/agent.py` in full to find the current locations of:
`_WEAKNESS_KEYWORDS`, `_ATTACKER_KEYWORDS`, `_DEFENDER_KEYWORDS`, `_FORBIDDEN_EXPLANATION_TERMS`,
`_wants_weakest_operator()`, `_wants_specific_side()`, `_fetch_operator_roles()`,
`_run_explanation_model()`, `EVALUATION_EXPLANATION_SYSTEM_PROMPT`,
`ROSTER_EVALUATION_EXPLANATION_SYSTEM_PROMPT`, `_explain_evaluation()`, `_pick_payload()`,
`_missing_operator_names()`, `_ensure_all_operators_named()`, `_explain_roster_evaluation()`,
`_single_operator_response()`, `answer_evaluation()`.

Create `siege_coach_backend/agents/evaluation_flow.py` with:
- Module docstring: `"""Evaluation agent: Impact Score explanation orchestration -- deterministic scoring (domain.impact_score) plus an LLM explanation layer."""`
- Needed imports: `import logging`, `from typing import Dict, List, Optional`
- `from siege_coach_backend.clients.anthropic_client import ask_model`
- `from siege_coach_backend.data.connection import get_conn`
- `from siege_coach_backend.data.replay_ingest import get_coaching_signals`
- `import siege_coach_backend.domain.impact_score as evaluation` (matches the existing local
  alias `evaluation` that `answer_evaluation()`'s body already uses internally — check the
  actual current body to confirm the exact alias name in use and match it exactly, don't assume)
- `logger = logging.getLogger(__name__)`
- All the constants and functions listed above, copied verbatim from `agent.py`. Note
  `_fetch_operator_roles()`'s body calls `get_conn()` — resolves via the import above.
  `answer_evaluation()`'s body calls `get_coaching_signals()` — resolves via the import above.

- [ ] **Step 2: Delete the moved code from `agent.py`, add the import**

Delete every constant/function listed in Step 1 from `agent.py`. Add
`from siege_coach_backend.agents.evaluation_flow import answer_evaluation` to `agent.py`'s import
block (this is the only symbol from this whole block that `agent.py`'s remaining code — the
`answer()` dispatcher, soon `dispatch.py` — actually calls).

- [ ] **Step 3: Move and update the test file**

```bash
git mv tests/test_agent_evaluation.py tests/agents/test_evaluation_flow.py
```

Update its import from `import siege_coach_backend.agent as agent` to
`import siege_coach_backend.agents.evaluation_flow as evaluation_flow`, and rewrite every
`agent.answer_evaluation` (and any other `agent.` reference to the moved private helpers, if the
test file reaches into them directly — check) to `evaluation_flow.`.

- [ ] **Step 4: Run the full test suite**

```bash
../../../venv/Scripts/python.exe -m pytest tests/ -q
```

Expected: all 249 tests pass. This is the largest single extraction in the plan — if something
breaks, it's most likely a missed import or a call site still referencing the old `agent.`
prefix; read the traceback's exact `NameError`/`AttributeError`/`ImportError` target before
guessing.

- [ ] **Step 5: Commit**

```bash
git add -A
git commit -m "refactor: extract agents/evaluation_flow.py from agent.py (#30)"
```

---

### Task 14: Extract `agents/match_detail.py` from `agent.py`

**Files:**
- Create: `siege_coach_backend/agents/match_detail.py`
- Modify: `siege_coach_backend/agent.py`
- Rename test: `tests/test_agent_match_history.py` → `tests/agents/test_match_detail.py`

**Interfaces:**
- Produces: `siege_coach_backend.agents.match_detail.answer_match_detail(question, username) ->
  dict`, `.answer_match_history(question, classification) -> dict` — consumed by Task 15's
  `dispatch.py`.

- [ ] **Step 1: Create the file**

Read `siege_coach_backend/agent.py` in full to find the current locations of:
`MATCH_DETAIL_EXPLANATION_SYSTEM_PROMPT`, `_explain_match_detail()`, `answer_match_detail()`,
`answer_match_history()`.

Create `siege_coach_backend/agents/match_detail.py` with:
- Module docstring: `"""Match-detail/match-history agent: answers questions about specific ingested replay matches."""`
- Needed imports: `import logging`, `from typing import Dict`
- `from siege_coach_backend.clients.anthropic_client import ask_model`
- `from siege_coach_backend.data.replay_ingest import get_match_detail, get_match_history`
- `logger = logging.getLogger(__name__)`
- `MATCH_DETAIL_EXPLANATION_SYSTEM_PROMPT`, `_explain_match_detail()`, `answer_match_detail()`,
  `answer_match_history()`, copied verbatim from `agent.py`.

- [ ] **Step 2: Delete the moved code from `agent.py`, add the import**

Delete `MATCH_DETAIL_EXPLANATION_SYSTEM_PROMPT`, `_explain_match_detail()`,
`answer_match_detail()`, `answer_match_history()` from `agent.py`. Add
`from siege_coach_backend.agents.match_detail import answer_match_detail, answer_match_history`
to `agent.py`'s import block. Check whether `agent.py`'s import of
`from siege_coach_backend.data.replay_ingest import get_coaching_signals, get_match_history,
get_match_detail` (from Task 7) still needs `get_match_history`/`get_match_detail` after this
move — likely not, since those are now only called from `match_detail.py`; trim `agent.py`'s
import to just `get_coaching_signals` if that's the only one still used directly in what remains
of `agent.py` (verify by grepping the file after this deletion, don't assume).

- [ ] **Step 3: Move and update the test file**

```bash
git mv tests/test_agent_match_history.py tests/agents/test_match_detail.py
```

Update its import from `import siege_coach_backend.agent as agent` to
`import siege_coach_backend.agents.match_detail as match_detail`, and rewrite every
`agent.answer_match_history`/`agent.answer_match_detail` reference to
`match_detail.answer_match_history`/`match_detail.answer_match_detail`.

- [ ] **Step 4: Run the full test suite**

```bash
../../../venv/Scripts/python.exe -m pytest tests/ -q
```

Expected: all 249 tests pass.

- [ ] **Step 5: Commit**

```bash
git add -A
git commit -m "refactor: extract agents/match_detail.py from agent.py (#30)"
```

---

### Task 15: What remains of `agent.py` becomes `dispatch.py` + `cli.py`

**Files:**
- Create: `siege_coach_backend/dispatch.py`, `siege_coach_backend/cli.py`
- Delete: `siege_coach_backend/agent.py`
- Modify: `siege_coach_backend/server.py`
- Rename/merge tests: `tests/test_agent_resolve_followup.py` + `tests/test_agent_default_username.py` → `tests/test_dispatch.py`

**Interfaces:**
- Produces: `siege_coach_backend.dispatch.answer(question, verbose=False, max_retries=2,
  narrate=True, default_username=None) -> dict`, `.resolve_followup(history, question) -> str` —
  consumed by `server.py`'s `/api/ask` and `cli.py`'s `main()`.
- Produces: `siege_coach_backend.cli.main() -> None` — the CLI entrypoint, run via
  `python -m siege_coach_backend.cli "question"`.

- [ ] **Step 1: Read what's left of `agent.py`**

By this point `agent.py` should contain only: the imports gathered from Tasks 1-14, `answer()`,
`_log_answer_summary()`, `FOLLOWUP_RESOLUTION_SYSTEM_PROMPT`, `resolve_followup()`, and `main()`
(plus the `if __name__ == "__main__":` guard). Read the full file to confirm nothing else
remains — if something unexpected is still there, it was missed by an earlier task; move it to
whichever new module it actually belongs with per the design spec's Section 2 table, not into
`dispatch.py`/`cli.py` by default.

- [ ] **Step 2: Create `dispatch.py`**

Create `siege_coach_backend/dispatch.py` with:
- Module docstring: `"""The orchestrator: classify_intent() -> pick an agent -> time it -> log a summary line."""`
- `import time`, `import logging`, `from typing import Dict, List, Optional`
- `from siege_coach_backend.clients.anthropic_client import ask_model`
- `from siege_coach_backend.router import classify_intent`
- `from siege_coach_backend.data.schema_context import get_schema_context`
- `from siege_coach_backend.agents.sql import extract_sql, validate_generated_sql, run_query, build_retry_prompt, SYSTEM_PROMPT`
- `from siege_coach_backend.agents.evaluation_flow import answer_evaluation`
- `from siege_coach_backend.agents.live import answer_live`
- `from siege_coach_backend.agents.match_detail import answer_match_detail, answer_match_history`
- `from siege_coach_backend.agents.narration import _attach_narration`
- `logger = logging.getLogger(__name__)`
- `FOLLOWUP_RESOLUTION_SYSTEM_PROMPT`, `_log_answer_summary()`, `answer()`, `resolve_followup()`,
  copied verbatim from `agent.py`.

- [ ] **Step 3: Create `cli.py`**

Create `siege_coach_backend/cli.py` with:
- Module docstring: `"""CLI entrypoint. Run: python -m siege_coach_backend.cli "your question here\""""`
- `import os`, `import sys`
- `from siege_coach_backend.config.logging_config import configure_logging`
- `from siege_coach_backend.data.replay_ingest import sync_replays` (or whatever `main()`'s
  replay-sync call site actually imports — check the current body)
- `from siege_coach_backend.dispatch import answer`
- `main()`, copied verbatim from `agent.py`.
- At the bottom: `if __name__ == "__main__":` / `    main()`.

- [ ] **Step 4: Delete `agent.py`, update `server.py`**

```bash
git rm siege_coach_backend/agent.py
```

In `siege_coach_backend/server.py`: replace `import siege_coach_backend.agent as agent` with
`from siege_coach_backend.dispatch import answer, resolve_followup`. Update the two call sites in
`/api/ask` (`agent.resolve_followup(...)` → `resolve_followup(...)`, `agent.answer(...)` →
`answer(...)`). Check `tests/test_server.py`'s mocking pattern
(`patch.object(server.agent, "resolve_followup", ...)`) — this needs to become
`patch.object(server, "resolve_followup", ...)` (patching the name directly on the `server`
module now that it's imported by name rather than accessed via a `server.agent.` submodule
reference); update every such mock in `tests/test_server.py`.

- [ ] **Step 5: Merge and update the dispatch test file**

```bash
git mv tests/test_agent_resolve_followup.py tests/test_dispatch.py
```

Append `tests/test_agent_default_username.py`'s test functions into `tests/test_dispatch.py`
(read both files first), then:

```bash
git rm tests/test_agent_default_username.py
```

Update `tests/test_dispatch.py`'s import from `import siege_coach_backend.agent as agent` to
`import siege_coach_backend.dispatch as dispatch`, and rewrite every `agent.answer`/
`agent.resolve_followup` reference to `dispatch.answer`/`dispatch.resolve_followup`.

- [ ] **Step 6: Run the full test suite**

```bash
../../../venv/Scripts/python.exe -m pytest tests/ -q
```

Expected: all 249 tests pass (test count unchanged — two files merged into one, none added or
removed).

- [ ] **Step 7: Manual entrypoint spot-check (both entrypoints, for real this time)**

```bash
../../../venv/Scripts/python.exe -m siege_coach_backend.cli "What operator has the highest win rate?"
```

Expected: a real answer prints, same as Task 1 Step 5's spot-check but via the new `-m` module
invocation instead of a direct file path.

```bash
../../../venv/Scripts/python.exe -m uvicorn siege_coach_backend.server:app --port 8001 &
sleep 2
curl -s -X POST http://localhost:8001/api/ask -H "Content-Type: application/json" -d '{"question": "What operator has the highest win rate?", "history": []}'
kill %1
```

Expected: a JSON response with a real answer, confirming `server.py`'s `/api/ask` route works
end-to-end through the new `dispatch.py` import. (Using port 8001 to avoid colliding with any
already-running dev server on 8000.)

- [ ] **Step 8: Commit**

```bash
git add -A
git commit -m "refactor: split remaining agent.py into dispatch.py + cli.py (#30)"
```

---

### Task 16: Move the fixture, reorganize remaining `tests/` files (`test_dispatch.py` already done)

**Files:**
- Move: `_replay_response.json` → `tests/fixtures/_replay_response.json`
- Modify: `tests/data/test_replay_ingest.py` (fixture path, again — permanent this time)
- Create: `tests/db/`, `tests/eval/` (new subdirs, each with its own small `conftest.py`)
- Move: `tests/test_load.py`, `tests/test_load_encyclopedia_from_api.py`,
  `tests/test_backfill_engagement_outcomes.py`, `tests/test_backfill_map_ids.py`,
  `tests/test_setup_agent_role.py` → `tests/db/`
- Move: `tests/test_run_live_smoke.py`, `tests/test_run_live_smoke_match_detail.py` →
  `tests/eval/`

- [ ] **Step 1: Move the fixture**

```bash
mkdir -p tests/fixtures
git mv _replay_response.json tests/fixtures/_replay_response.json
```

In `tests/data/test_replay_ingest.py`, find the `FIXTURE_PATH = os.path.join(...)` line (Task 7
already updated this once to add an extra `".."`) and change it to:

```python
FIXTURE_PATH = os.path.join(os.path.dirname(__file__), "..", "fixtures", "_replay_response.json")
```

- [ ] **Step 2: Move the db-script tests**

```bash
mkdir -p tests/db
git mv tests/test_load.py tests/db/test_load.py
git mv tests/test_load_encyclopedia_from_api.py tests/db/test_load_encyclopedia_from_api.py
git mv tests/test_backfill_engagement_outcomes.py tests/db/test_backfill_engagement_outcomes.py
git mv tests/test_backfill_map_ids.py tests/db/test_backfill_map_ids.py
git mv tests/test_setup_agent_role.py tests/db/test_setup_agent_role.py
```

Create `tests/db/conftest.py`:

```python
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "db"))
```

These 5 files' imports (`import load`, `import load_encyclopedia_from_api as enc_loader`, `import
backfill_engagement_outcomes`, `import backfill_map_ids`, `import setup_agent_role`) stay
unchanged — they import standalone `db/` scripts by bare name, which this new `conftest.py`
makes resolvable again (equivalent to what the old repo-root `tests/conftest.py` used to do for
this purpose, now scoped to just this subdirectory).

- [ ] **Step 3: Move the eval-harness tests**

```bash
mkdir -p tests/eval
git mv tests/test_run_live_smoke.py tests/eval/test_run_live_smoke.py
git mv tests/test_run_live_smoke_match_detail.py tests/eval/test_run_live_smoke_match_detail.py
```

Create `tests/eval/conftest.py`:

```python
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "eval"))
```

Read both moved files first — they likely use `importlib.util`-based dynamic loading (per
`test_run_live_smoke.py`'s `import importlib.util` seen during planning) rather than a plain
`import run_live_smoke`, since `eval/run_live_smoke.py` isn't itself part of the installable
package. If either file constructs its module path relative to `__file__` or `Path(__file__).
parent`, update that relative path by one extra `".."` to account for the file moving one
directory deeper (`tests/` → `tests/eval/`), the same kind of adjustment Task 7 made for the
replay fixture.

- [ ] **Step 4: Run the full test suite**

```bash
../../../venv/Scripts/python.exe -m pytest tests/ -q
```

Expected: all 249 tests pass, discovered across the new `tests/db/`, `tests/eval/`,
`tests/fixtures/` layout.

- [ ] **Step 5: Commit**

```bash
git add -A
git commit -m "refactor: move fixture to tests/fixtures/, mirror db/ and eval/ test layout"
```

---

### Task 17: Update dev scripts and `CLAUDE.md`

**Files:**
- Modify: `scripts/dev.ps1`, `scripts/dev-backend.ps1`, `CLAUDE.md`

- [ ] **Step 1: Update `scripts/dev-backend.ps1`**

Read the current file. Replace:

```powershell
Set-Location (Join-Path $repoRoot "agent")
& (Join-Path $repoRoot "venv\Scripts\python.exe") -m uvicorn server:app --reload --port 8000
```

with:

```powershell
Set-Location $repoRoot
& (Join-Path $repoRoot "venv\Scripts\python.exe") -m uvicorn siege_coach_backend.server:app --reload --port 8000
```

(Drop the `Set-Location` into `agent/` entirely — `uvicorn` now runs from repo root, and the
module path `siege_coach_backend.server:app` resolves via the editable install regardless of
cwd, so the explicit repo-root `Set-Location` is mostly for safety/clarity, not a requirement.)

- [ ] **Step 2: Update `scripts/dev.ps1`**

Read the current file. Change:

```powershell
Set-Location (Join-Path $repoRoot "frontend")
```

to:

```powershell
Set-Location (Join-Path $repoRoot "siege_coach_frontend")
```

- [ ] **Step 3: Update `CLAUDE.md`**

Read the current file's tech-stack table (Backend server row, Frontend row) and file map section.
Update:
- Backend server row: `agent/server.py` → `siege_coach_backend/server.py`; note the new run
  command (`uvicorn siege_coach_backend.server:app --reload --port 8000` from repo root, or
  `scripts/dev-backend.ps1`).
- Frontend row: `frontend/` → `siege_coach_frontend/`.
- The file map (currently a tree under "File map"): replace the flat `agent/` listing with the
  new `siege_coach_backend/` tree (mirroring this plan's directory structure — `agents/`,
  `clients/`, `data/`, `domain/`, `config/`, plus `dispatch.py`/`cli.py`/`router.py`/`server.py`
  at the top level), update `frontend/` to `siege_coach_frontend/`, and add a note that `tests/`
  now mirrors this structure (`tests/agents/`, `tests/clients/`, `tests/data/`, `tests/domain/`,
  `tests/db/`, `tests/eval/`, `tests/fixtures/`).
- Any other stray mentions of `agent/` or `frontend/` as literal paths elsewhere in the file
  (search for both strings across the whole file, not just the two sections above).

- [ ] **Step 4: Commit**

```bash
git add -A
git commit -m "docs: update dev scripts and CLAUDE.md for the package restructure"
```

---

### Task 18: Full regression, manual verification, CHANGELOG

**Files:**
- Modify: `CHANGELOG.md`

- [ ] **Step 1: Run the full pytest suite**

```bash
../../../venv/Scripts/python.exe -m pytest tests/ -q
```

Expected: all 249 tests pass, discovered from the fully reorganized `tests/` tree.

- [ ] **Step 2: Run all three eval suites**

```bash
../../../../venv/Scripts/python.exe eval/run_eval.py
../../../../venv/Scripts/python.exe eval/run_live_smoke.py
../../../../venv/Scripts/python.exe eval/run_api_eval.py
```

(Run from the repo root of this worktree — these scripts no longer need to be run from inside
`agent/`, since Task 1 deleted their `sys.path.insert(0, str(ROOT / "agent"))` hacks in favor of
the editable install. Adjust the relative venv path if running from a different cwd than these
commands assume.)

Expected: historical 49/49, live smoke 33/33 (without `--live`), API 7/7 — unchanged from the
pre-restructure baseline, proving zero behavior change across the entire reorganization.

- [ ] **Step 3: Fresh-clone-style verification**

```bash
../../../venv/Scripts/python.exe -m pip uninstall -y siege-coach-backend
../../../venv/Scripts/python.exe -m pip install -e .
../../../venv/Scripts/python.exe -m pytest tests/ -q
```

Expected: uninstall + reinstall + full suite pass confirms the package installs cleanly from
scratch, not just that it happened to work incrementally through 17 prior tasks.

- [ ] **Step 4: Write the CHANGELOG entry**

Read the current top of `CHANGELOG.md` first to confirm the next version number (should be
immediately after v3.27 — check, don't assume) and match its established style (test-count
summary line, "What changed", "Why"). Cover: the two directory renames, the 6-tier package
structure, the `agent.py` split into `dispatch.py`/`cli.py`/5 `agents/*.py` files, the
`get_conn()` consolidation (#28), the `tests/` mirror, and the `_replay_response.json` /
`embed_schema.py` relocations. Reference the design spec:
`docs/superpowers/specs/2026-07-11-backend-package-restructure-design.md`.

- [ ] **Step 5: Commit**

```bash
git add CHANGELOG.md
git commit -m "test(eval): full regression + CHANGELOG for backend package restructure (#26, #28, #30)"
```

## Self-Review Notes (completed during plan authoring)

- **Spec coverage:** Section 1 (renames) → Task 1. Section 2 (package structure) → Tasks 2-15.
  Section 3 (test mirror) → Tasks 5, 6, 7, 8, 10-16 (each move task relocates its own tests
  alongside the source). Section 4 (packaging) → Task 1. Section 5 (import migration) → every
  task's import-update steps. Section 6 (dev scripts/docs) → Task 17. Section 7
  (testing/verification) → every task's test-run step plus Task 18's full regression.
- **Placeholder scan:** every step names exact files, exact import strings, or exact new file
  contents. The handful of "check the actual current body before assuming X" notes (Tasks
  11-15) are not placeholders — they're honest flags that this plan was written from a single
  read of `agent.py` at planning time, and 4-5 prior tasks' edits will have shifted exact line
  numbers/import lists by the time each later task runs; the plan tells the implementer exactly
  what to verify and why, rather than asserting a stale line number as fact.
- **Type consistency:** every function signature referenced across tasks (`answer_evaluation`,
  `answer_live`, `answer_match_detail`, `answer_match_history`, `narrate_rows`,
  `_attach_narration`, `get_conn`, `get_agent_conn`, `run_query`, `validate_generated_sql`) is
  used with the same name and argument shape at every task boundary that produces or consumes it.
