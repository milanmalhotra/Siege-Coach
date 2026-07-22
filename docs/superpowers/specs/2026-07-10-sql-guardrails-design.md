# SQL Guardrails for LLM-Generated Queries — Design

**Date:** 2026-07-10
**Issue:** #24 (architecture review 2026-07-10, §3.1)
**Status:** Shipped in v3.25 (Approach A; user delegated detail decisions 2026-07-10)

## Problem

`run_query()` (`agent/agent.py`) executes whatever SQL the LLM returns, on a
connection that owns every table. The SQL author is a model whose prompt contains
untrusted user text, so a prompt-injected `DROP TABLE` — or an innocently
hallucinated `UPDATE`, or an unbounded cross join over 4M rows — can corrupt or
hang the database. The retry loop feeds errors back to the model, so a failed
destructive attempt gets retried. The replay tables are irreplaceable
(quota-limited uploads).

## Solution: three independent layers, prompt unchanged

Defense in depth — each layer alone blocks the main threat; together a bypass of
any one still leaves the database safe. The LLM prompt is not touched.

### Layer 1 — read-only Postgres role (the real backstop)

A dedicated role `siege_agent_ro` with `SELECT`-only privileges, enforced by
Postgres itself regardless of what SQL reaches it.

Provisioned by a new idempotent script **`db/setup_agent_role.py`**:

- Connects as the admin user via `DATABASE_URL`.
- Reads the role name and password out of `AGENT_DATABASE_URL` (single source
  of truth — the script and the runtime can never disagree).
- `CREATE ROLE ... LOGIN PASSWORD ...` if missing, else `ALTER ROLE` to update
  the password (Postgres has no `CREATE ROLE IF NOT EXISTS`, hence a script
  rather than a block in `schema.sql`, which stays a pure re-runnable DDL file).
- Grants: `CONNECT` on the database, `USAGE` on schema `public`,
  `SELECT ON ALL TABLES IN SCHEMA public`, and
  `ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES` so tables
  created later by the admin user are readable without re-running the script.
- Safe to re-run any time (mirrors `schema.sql`'s design philosophy).

New env var in `.env` / `.env.example`:

```
AGENT_DATABASE_URL=postgresql://siege_agent_ro:<password>@localhost/siege_coach
```

### Layer 2 — session limits on the agent connection

New **`get_agent_conn()`** in `agent/agent.py`, alongside the existing
`get_conn()` (which keeps full privileges for trusted internal queries like
`_fetch_operator_roles()`):

- Connects with `AGENT_DATABASE_URL`; if unset, falls back to `DATABASE_URL`
  and logs a one-time warning that the role layer is absent (graceful for
  fresh clones — layers 2 and 3 still hold).
- Either way passes
  `options="-c statement_timeout=15000 -c default_transaction_read_only=on"`
  to `psycopg2.connect()`, so both settings are active from the first query —
  no separate `SET` round-trips, nothing to forget.
- A statement that exceeds 15s is cancelled by Postgres with a
  `QueryCanceled` error, which folds into the existing retry loop.

### Layer 3 — single-SELECT pre-check

New **`validate_generated_sql(sql: str)`** in `agent/agent.py`, called at the
top of `run_query()` before any connection is opened. Rejects (raises
`ValueError` with a descriptive message) unless:

- the text is non-empty, and
- after stripping at most one trailing semicolon (the prompt requires one),
  no other `;` remains (single statement), and
- the first keyword is `SELECT` or `WITH` (case-insensitive).

The check is deliberately naive — no SQL parser dependency. A false rejection
(e.g. a semicolon inside a string literal) raises, the existing retry loop
feeds the message back to the model, and the model regenerates. That failure
mode is benign because this is the third layer, not the first.

This closes the read-only loophole: `default_transaction_read_only` is a
session setting a connection could turn back off with `SET`, but a `SET`
statement can never pass the pre-check.

## What does NOT change

- The SQL-generation prompt (`SYSTEM_PROMPT`) — unchanged.
- `get_conn()` and its eight copy-pasted siblings across the codebase — the
  duplication is a separate backlog item; this change touches only the LLM path.
- The retry-loop structure in `answer()` — rejections and timeouts are just new
  error strings flowing through the existing mechanism.
- No row cap — mentioned in the review's problem statement but not in the
  issue's fix list; the statement timeout bounds runaway queries.

## Error handling

| Failure | Behavior |
|---|---|
| Pre-check rejection | `ValueError` from `run_query()` → existing retry loop → model regenerates |
| Write attempted (role or session layer) | Postgres error → retry loop |
| Statement exceeds 15s | Postgres `QueryCanceled` → retry loop |
| `AGENT_DATABASE_URL` unset | Fall back to `DATABASE_URL`, warn once, layers 2+3 still active |
| Role exists on re-run of setup script | `ALTER ROLE` path — idempotent, no error |

## Testing

New `tests/test_agent_guardrails.py`:

1. **Validator matrix** — accepts: bare `SELECT`, `WITH ... SELECT`, with/without
   trailing semicolon, leading whitespace, lowercase keywords. Rejects: empty
   string, `UPDATE`/`DELETE`/`DROP`/`INSERT`/`SET`, two statements
   (`SELECT 1; SELECT 2`), a `SELECT` with a trailing second statement.
2. **`get_agent_conn()`** — with `AGENT_DATABASE_URL` set, connects to it with
   the guardrail options; unset, falls back to `DATABASE_URL` with the same
   options and warns (mock `psycopg2.connect`, capture kwargs).
3. **`run_query()`** — rejected SQL raises *before* any connection is opened
   (mock the connection factory, assert not called).

Regression: full pytest suite, historical eval (`eval/run_eval.py`, 49 cases —
this is the affected path), live smoke (`eval/run_live_smoke.py`, 33 fixture
cases). Scores recorded in `CHANGELOG.md` per project convention.

## Manual setup steps (one-time, documented in CHANGELOG entry)

1. Add `AGENT_DATABASE_URL` with a generated password to `.env`.
2. Run `venv/Scripts/python db/setup_agent_role.py`.
