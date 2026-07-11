# SQL Guardrails (#24) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** LLM-generated SQL in `run_query()` runs behind three independent guardrails: a SELECT-only Postgres role, a 15s statement timeout + read-only transaction mode set at connection time, and a single-SELECT/WITH pre-check that folds rejections into the existing retry loop.

**Architecture:** All runtime changes live in `agent/agent.py` (a `validate_generated_sql()` pre-check and a `get_agent_conn()` connection factory used only by `run_query()`); role provisioning is a new idempotent script `db/setup_agent_role.py`. The SQL-generation prompt and the retry loop are untouched. Spec: `docs/superpowers/specs/2026-07-10-sql-guardrails-design.md`.

**Tech Stack:** Python, psycopg2, pytest. No new dependencies.

## Global Constraints

- Run Python via the main checkout's venv: `C:\Users\mnm04\Desktop\Siege Coach\venv\Scripts\python.exe` (system python is a broken 3.8). Worktree root: `C:\Users\mnm04\Desktop\Siege Coach\.claude\worktrees\sql-guardrails`.
- Tests import `agent` as a top-level module (`tests/conftest.py` already puts `agent/` on `sys.path`); they use `unittest.mock.patch` / `monkeypatch`, plain test functions, no classes required.
- Do NOT modify `SYSTEM_PROMPT`, the retry loop in `answer()`, `get_conn()`, or any other module's connection helper.
- Never open a real DB connection from a unit test — mock `psycopg2.connect`.
- Commit after each task with a conventional-commit message ending in the Claude co-author trailer.

---

### Task 1: `validate_generated_sql()` pre-check wired into `run_query()`

**Files:**
- Modify: `agent/agent.py` (add `validate_generated_sql()` above `run_query()` at ~line 430; call it at the top of `run_query()`)
- Test: `tests/test_agent_guardrails.py` (create)

**Interfaces:**
- Produces: `agent.validate_generated_sql(sql: str) -> None` — raises `ValueError` on rejection, returns `None` on acceptance. `agent.run_query(sql)` calls it before opening any connection.
- Consumes: nothing from other tasks.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_agent_guardrails.py`:

```python
"""Guardrails for LLM-generated SQL (issue #24): validate_generated_sql(),
get_agent_conn(), and run_query()'s wiring. No real DB connections are made."""
from unittest.mock import MagicMock, patch

import pytest

import agent


# --- validate_generated_sql -------------------------------------------------

@pytest.mark.parametrize("sql", [
    "SELECT * FROM operators;",
    "SELECT 1",                                   # no trailing semicolon
    "select name from maps;",                      # lowercase keyword
    "  \n SELECT 1;",                              # leading whitespace
    "WITH t AS (SELECT 1) SELECT * FROM t;",
    "with t as (select 1) select * from t",
])
def test_validate_accepts_single_select_or_with(sql):
    assert agent.validate_generated_sql(sql) is None


@pytest.mark.parametrize("sql", [
    "",
    "   \n  ",
    ";",
    "DROP TABLE round_performance;",
    "UPDATE operators SET name = 'x';",
    "DELETE FROM maps;",
    "INSERT INTO maps (name) VALUES ('x');",
    "SET default_transaction_read_only = off;",
    "TRUNCATE round_performance;",
    "SELECT 1; SELECT 2;",                         # two statements
    "SELECT 1; DROP TABLE maps;",                  # piggybacked write
    "EXPLAIN SELECT 1;",                           # not SELECT/WITH
])
def test_validate_rejects_non_single_select(sql):
    with pytest.raises(ValueError):
        agent.validate_generated_sql(sql)


def test_rejection_message_names_the_guardrail():
    with pytest.raises(ValueError, match="single SELECT/WITH"):
        agent.validate_generated_sql("DROP TABLE maps;")


# --- run_query wiring --------------------------------------------------------

def test_run_query_rejects_before_opening_a_connection():
    with patch.object(agent, "get_agent_conn") as mock_conn_factory:
        with pytest.raises(ValueError):
            agent.run_query("DROP TABLE round_performance;")
    mock_conn_factory.assert_not_called()
```

(The last test also pins Task 2's factory name, `get_agent_conn` — until Task 2 lands, `run_query()` may still call `get_conn()`; see Step 3.)

- [ ] **Step 2: Run the new tests to verify they fail**

Run: `C:\Users\mnm04\Desktop\Siege Coach\venv\Scripts\python.exe -m pytest tests/test_agent_guardrails.py -v`
Expected: FAIL / ERROR with `AttributeError: ... has no attribute 'validate_generated_sql'`

- [ ] **Step 3: Implement**

In `agent/agent.py`, insert immediately above `run_query()` (currently line ~430):

```python
_ALLOWED_SQL_STARTS = ("select", "with")


def validate_generated_sql(sql: str) -> None:
    """Guardrail layer 3 (issue #24): reject anything that isn't exactly one
    SELECT/WITH statement before it reaches the database. Deliberately naive
    (no SQL parser): a false rejection just raises, and the caller's retry
    loop feeds the message back to the model, which regenerates. Also blocks
    the SET statement that could undo the connection's read-only mode."""
    stripped = sql.strip()
    if not stripped:
        raise ValueError("Generated SQL was rejected: it is empty.")
    body = stripped[:-1].rstrip() if stripped.endswith(";") else stripped
    if ";" in body:
        raise ValueError(
            "Generated SQL was rejected: it must be a single SELECT/WITH "
            "statement, but more than one statement was found."
        )
    first_word = body.split(None, 1)[0].lower() if body else ""
    if first_word not in _ALLOWED_SQL_STARTS:
        raise ValueError(
            "Generated SQL was rejected: only a single SELECT/WITH query is "
            f"allowed, got a statement starting with {first_word!r}."
        )
```

And add the call as the first line of `run_query()`. Until Task 2 exists, also add a temporary alias so the wiring test can patch the factory by its final name:

```python
def get_agent_conn():
    return get_conn()  # replaced with the real guardrailed factory in Task 2


def run_query(sql: str) -> List[Dict]:
    validate_generated_sql(sql)
    conn = get_agent_conn()
    try:
        cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        cur.execute(sql)
        rows = cur.fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()
```

- [ ] **Step 4: Run the new tests, then the full suite**

Run: `C:\Users\mnm04\Desktop\Siege Coach\venv\Scripts\python.exe -m pytest tests/test_agent_guardrails.py -v`
Expected: all PASS

Run: `C:\Users\mnm04\Desktop\Siege Coach\venv\Scripts\python.exe -m pytest tests/ -q`
Expected: 167 pre-existing tests still pass + the new ones (no regressions)

- [ ] **Step 5: Commit**

```bash
git add tests/test_agent_guardrails.py agent/agent.py
git commit -m "feat(agent): reject non-single-SELECT LLM SQL before execution (#24)"
```

---

### Task 2: `get_agent_conn()` — guardrailed connection for the LLM path

**Files:**
- Modify: `agent/agent.py` (replace Task 1's stub `get_agent_conn()`, next to `get_conn()` at ~line 167; add `import logging` to the stdlib import block)
- Test: `tests/test_agent_guardrails.py` (append)

**Interfaces:**
- Consumes: `validate_generated_sql()` / `run_query()` wiring from Task 1.
- Produces: `agent.get_agent_conn()` — returns a psycopg2 connection built from `AGENT_DATABASE_URL` (fallback `DATABASE_URL`, warn once) with `options="-c statement_timeout=15000 -c default_transaction_read_only=on"`. Module constant `agent.AGENT_CONN_OPTIONS` holds that options string. Module flag `agent._warned_missing_agent_url` (bool) tracks the one-time warning.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_agent_guardrails.py`:

```python
# --- get_agent_conn ----------------------------------------------------------

def test_agent_conn_uses_agent_url_with_guardrail_options(monkeypatch):
    monkeypatch.setenv("AGENT_DATABASE_URL", "postgresql://siege_agent_ro:pw@localhost/siege_coach")
    with patch.object(agent.psycopg2, "connect", return_value=MagicMock()) as mock_connect:
        agent.get_agent_conn()
    mock_connect.assert_called_once_with(
        "postgresql://siege_agent_ro:pw@localhost/siege_coach",
        options="-c statement_timeout=15000 -c default_transaction_read_only=on",
    )


def test_agent_conn_falls_back_to_database_url_with_options(monkeypatch):
    monkeypatch.delenv("AGENT_DATABASE_URL", raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql://localhost/siege_coach")
    monkeypatch.setattr(agent, "_warned_missing_agent_url", False)
    with patch.object(agent.psycopg2, "connect", return_value=MagicMock()) as mock_connect:
        agent.get_agent_conn()
    mock_connect.assert_called_once_with(
        "postgresql://localhost/siege_coach",
        options="-c statement_timeout=15000 -c default_transaction_read_only=on",
    )


def test_agent_conn_fallback_warns_exactly_once(monkeypatch, caplog):
    monkeypatch.delenv("AGENT_DATABASE_URL", raising=False)
    monkeypatch.setattr(agent, "_warned_missing_agent_url", False)
    with patch.object(agent.psycopg2, "connect", return_value=MagicMock()):
        with caplog.at_level("WARNING"):
            agent.get_agent_conn()
            agent.get_agent_conn()
    warnings = [r for r in caplog.records if "AGENT_DATABASE_URL" in r.message]
    assert len(warnings) == 1


def test_plain_get_conn_has_no_guardrail_options(monkeypatch):
    """Trusted internal queries must keep full privileges -- no options kwarg."""
    monkeypatch.setenv("DATABASE_URL", "postgresql://localhost/siege_coach")
    with patch.object(agent.psycopg2, "connect", return_value=MagicMock()) as mock_connect:
        agent.get_conn()
    mock_connect.assert_called_once_with("postgresql://localhost/siege_coach")
```

- [ ] **Step 2: Run the new tests to verify they fail**

Run: `C:\Users\mnm04\Desktop\Siege Coach\venv\Scripts\python.exe -m pytest tests/test_agent_guardrails.py -v -k agent_conn`
Expected: the three `agent_conn` tests FAIL (stub delegates to `get_conn()`, no options kwarg); `test_plain_get_conn_has_no_guardrail_options` PASSES already.

- [ ] **Step 3: Implement**

In `agent/agent.py`: add `import logging` to the stdlib imports (after `import json`), add a module logger next to the other module-level constants, and replace Task 1's stub with the real factory placed directly under `get_conn()`:

```python
logger = logging.getLogger(__name__)

AGENT_CONN_OPTIONS = "-c statement_timeout=15000 -c default_transaction_read_only=on"
_warned_missing_agent_url = False


def get_agent_conn():
    """Connection used ONLY for LLM-generated SQL (issue #24). Connects as the
    SELECT-only role from AGENT_DATABASE_URL when configured (falls back to
    DATABASE_URL with a one-time warning so a fresh clone still works), and
    always applies a 15s statement timeout plus read-only transaction mode via
    connection options, so both are active before the first query runs."""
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

- [ ] **Step 4: Run the new tests, then the full suite**

Run: `C:\Users\mnm04\Desktop\Siege Coach\venv\Scripts\python.exe -m pytest tests/test_agent_guardrails.py -v`
Expected: all PASS

Run: `C:\Users\mnm04\Desktop\Siege Coach\venv\Scripts\python.exe -m pytest tests/ -q`
Expected: full suite passes

- [ ] **Step 5: Commit**

```bash
git add tests/test_agent_guardrails.py agent/agent.py
git commit -m "feat(agent): run LLM SQL on a guardrailed connection (timeout + read-only) (#24)"
```

---

### Task 3: `db/setup_agent_role.py` + `.env.example`

**Files:**
- Create: `db/setup_agent_role.py`
- Modify: `.env.example` (add `AGENT_DATABASE_URL` line after `DATABASE_URL`)
- Test: `tests/test_setup_agent_role.py` (create)

**Interfaces:**
- Consumes: nothing from other tasks (script is standalone).
- Produces: `setup_agent_role.main()` — provisions the role; exits via `sys.exit(str)` when `AGENT_DATABASE_URL` is missing or lacks username/password. (`tests/conftest.py` already puts `db/` on `sys.path`, so tests do `import setup_agent_role`.)

- [ ] **Step 1: Write the failing tests**

Create `tests/test_setup_agent_role.py`:

```python
"""db/setup_agent_role.py provisions the SELECT-only role for LLM SQL (#24).
All DB access is mocked -- these tests only pin the script's SQL and guards."""
from unittest.mock import MagicMock, patch

import pytest

import setup_agent_role


def _admin_conn(role_exists: bool):
    """A mock admin connection whose cursor answers the script's two lookups:
    current_database() -> 'siege_coach', pg_roles existence -> role_exists."""
    cursor = MagicMock()
    cursor.fetchone.side_effect = [("siege_coach",), ((1,) if role_exists else None)]
    conn = MagicMock()
    conn.cursor.return_value = cursor
    return conn, cursor


def _executed_sql(cursor):
    return [str(call.args[0]) for call in cursor.execute.call_args_list]


def test_exits_when_agent_url_missing(monkeypatch):
    monkeypatch.delenv("AGENT_DATABASE_URL", raising=False)
    with pytest.raises(SystemExit):
        setup_agent_role.main()


def test_exits_when_url_lacks_credentials(monkeypatch):
    monkeypatch.setenv("AGENT_DATABASE_URL", "postgresql://localhost/siege_coach")
    with pytest.raises(SystemExit):
        setup_agent_role.main()


def test_creates_role_and_grants_select_when_missing(monkeypatch):
    monkeypatch.setenv("AGENT_DATABASE_URL", "postgresql://siege_agent_ro:pw@localhost/siege_coach")
    conn, cursor = _admin_conn(role_exists=False)
    with patch.object(setup_agent_role.psycopg2, "connect", return_value=conn):
        setup_agent_role.main()
    executed = " || ".join(_executed_sql(cursor))
    assert "CREATE ROLE" in executed
    assert "ALTER ROLE" not in executed
    assert "GRANT SELECT ON ALL TABLES IN SCHEMA public" in executed
    assert "ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES" in executed
    assert conn.autocommit is True


def test_updates_password_when_role_exists(monkeypatch):
    monkeypatch.setenv("AGENT_DATABASE_URL", "postgresql://siege_agent_ro:newpw@localhost/siege_coach")
    conn, cursor = _admin_conn(role_exists=True)
    with patch.object(setup_agent_role.psycopg2, "connect", return_value=conn):
        setup_agent_role.main()
    executed = " || ".join(_executed_sql(cursor))
    assert "ALTER ROLE" in executed
    assert "CREATE ROLE" not in executed
```

Note: `psycopg2.sql.SQL.__str__` returns `Composed(...)`/`SQL(...)` reprs containing the raw template text, so the substring asserts above work without a live connection. If an assert fails on formatting, normalize with `.string` — but prefer keeping the simple `str()` form if it passes.

- [ ] **Step 2: Run the new tests to verify they fail**

Run: `C:\Users\mnm04\Desktop\Siege Coach\venv\Scripts\python.exe -m pytest tests/test_setup_agent_role.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'setup_agent_role'`

- [ ] **Step 3: Implement**

Create `db/setup_agent_role.py`:

```python
"""
Provision the SELECT-only Postgres role used for LLM-generated SQL (issue #24).

Reads the role name and password out of AGENT_DATABASE_URL (single source of
truth -- the script and the runtime can never disagree), connects as the admin
user from DATABASE_URL, and creates the role or updates its password, then
(re)grants read access. Idempotent -- safe to re-run any time, mirroring
schema.sql's design. New tables created later by the admin user are covered
by the ALTER DEFAULT PRIVILEGES grant, so this script only needs re-running
if the role or its password should change.

Usage: venv/Scripts/python db/setup_agent_role.py
"""
import os
import sys
from urllib.parse import unquote, urlsplit

import psycopg2
from psycopg2 import sql
from dotenv import load_dotenv

load_dotenv()


def main():
    agent_url = os.getenv("AGENT_DATABASE_URL")
    if not agent_url:
        sys.exit(
            "AGENT_DATABASE_URL is not set -- add it to .env first, e.g.\n"
            "AGENT_DATABASE_URL=postgresql://siege_agent_ro:<password>@localhost/siege_coach"
        )

    parsed = urlsplit(agent_url)
    role = unquote(parsed.username or "")
    password = unquote(parsed.password or "")
    if not role or not password:
        sys.exit("AGENT_DATABASE_URL must include both a username and a password.")

    admin_url = os.getenv("DATABASE_URL", "postgresql://localhost/siege_coach")
    conn = psycopg2.connect(admin_url)
    # Role/grant DDL shouldn't sit in an open transaction; commit each step.
    conn.autocommit = True
    try:
        cur = conn.cursor()
        cur.execute("SELECT current_database()")
        dbname = cur.fetchone()[0]

        cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,))
        if cur.fetchone():
            cur.execute(
                sql.SQL("ALTER ROLE {} WITH LOGIN PASSWORD %s").format(sql.Identifier(role)),
                (password,),
            )
            print(f"Role {role} already exists -- password updated.")
        else:
            cur.execute(
                sql.SQL("CREATE ROLE {} WITH LOGIN PASSWORD %s").format(sql.Identifier(role)),
                (password,),
            )
            print(f"Role {role} created.")

        cur.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
            sql.Identifier(dbname), sql.Identifier(role)))
        cur.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(sql.Identifier(role)))
        cur.execute(sql.SQL("GRANT SELECT ON ALL TABLES IN SCHEMA public TO {}").format(
            sql.Identifier(role)))
        cur.execute(sql.SQL(
            "ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO {}"
        ).format(sql.Identifier(role)))
        print(f"Granted CONNECT, USAGE, and SELECT (current + future tables) to {role}.")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
```

In `.env.example`, after the `DATABASE_URL` line, add:

```
AGENT_DATABASE_URL=postgresql://siege_agent_ro:your_password_here@localhost/siege_coach
```

- [ ] **Step 4: Run the new tests, then the full suite**

Run: `C:\Users\mnm04\Desktop\Siege Coach\venv\Scripts\python.exe -m pytest tests/test_setup_agent_role.py -v`
Expected: all PASS

Run: `C:\Users\mnm04\Desktop\Siege Coach\venv\Scripts\python.exe -m pytest tests/ -q`
Expected: full suite passes

- [ ] **Step 5: Commit**

```bash
git add db/setup_agent_role.py tests/test_setup_agent_role.py .env.example
git commit -m "feat(db): idempotent setup script for the SELECT-only agent role (#24)"
```

---

### Task 4: Provision locally, end-to-end verification, regression evals, CHANGELOG

This task runs in the main session (it touches the local DB, the user's `.env`, and spends eval API budget), not in an implementer subagent.

**Files:**
- Modify: `.env` (local only, gitignored — add `AGENT_DATABASE_URL` with a generated password)
- Modify: `CHANGELOG.md` (new version section at top)

**Interfaces:**
- Consumes: everything from Tasks 1–3.
- Produces: a provisioned `siege_agent_ro` role in the local DB; recorded eval scores.

- [ ] **Step 1: Add `AGENT_DATABASE_URL` to `.env`** (both the main checkout's `.env` and the worktree copy) with a password generated via `python -c "import secrets; print(secrets.token_urlsafe(24))"`.

- [ ] **Step 2: Run the setup script**

Run: `C:\Users\mnm04\Desktop\Siege Coach\venv\Scripts\python.exe db/setup_agent_role.py`
Expected: `Role siege_agent_ro created.` + grant confirmation. Re-run once to confirm idempotency (`password updated` path, no error).

- [ ] **Step 3: End-to-end guardrail verification against the real DB**

Run a scratch script that (a) confirms a plain `SELECT count(*) FROM round_performance` works on `get_agent_conn()`, (b) confirms `INSERT`/`UPDATE` on it fails with a permission or read-only error, (c) confirms `run_query("DROP TABLE maps;")` raises `ValueError` without touching the DB.

- [ ] **Step 4: Regression evals**

Run: `C:\Users\mnm04\Desktop\Siege Coach\venv\Scripts\python.exe eval/run_eval.py`
Expected: 49/49

Run: `C:\Users\mnm04\Desktop\Siege Coach\venv\Scripts\python.exe eval/run_live_smoke.py`
Expected: 33/33

- [ ] **Step 5: CHANGELOG entry** — new version section: what shipped (the three layers), eval scores, the one-time setup steps (`AGENT_DATABASE_URL` + `db/setup_agent_role.py`), and a note that the fallback path warns rather than fails.

- [ ] **Step 6: Commit**

```bash
git add CHANGELOG.md
git commit -m "test(eval): full regression + CHANGELOG for SQL guardrails (#24)"
```
