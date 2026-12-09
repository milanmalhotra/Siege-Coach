# tests — pytest conventions

Read the root `CLAUDE.md` first.

## This directory is not backend-only

33 test files spanning four different target areas:

| tests in | files | exercise |
|---|---|---|
| `agents/`, `clients/`, `data/`, `domain/` + 4 root files | 19 | `siege_coach_backend/` |
| `db/` | 7 | `db/` loaders, backfills, `schema.sql`, `setup_agent_role.py` |
| `eval/` | 6 | `eval/run_live_smoke.py` and `eval/run_router_eval.py`, plus `eval/cases.json`, `eval/narration_cases.json` and `eval/router_cases.json` ground-truth invariants (`test_cases_integrity.py`, `test_narration_cases_integrity.py`, `test_router_cases_integrity.py`) |
| `scripts/` | 1 | `scripts/embed_schema.py` |

`tests/` stays at the repo root, outside `siege_coach_backend/`. That is the conventional pytest
layout for a distributed package: it keeps tests out of the built wheel, and only one of the four
target areas is an importable package anyway.

## Conventions

- Run from the repo root: `venv/Scripts/python -m pytest` (system python is a broken 3.8).
- The tree mirrors the structure of whatever it tests.
- **`db/`, `eval/`, and `scripts/` are not importable packages**, and the three reach their
  targets by two different routes:
  - `tests/db/conftest.py` and `tests/eval/conftest.py` each `sys.path.insert` the sibling
    top-level dir (`../../db`, `../../eval`), which lets most test files there use a plain
    `import <module>` (e.g. `tests/db/test_load.py` does `import load`). Not every file in
    `tests/eval/` uses this route: `test_run_live_smoke.py` itself loads
    `eval/run_live_smoke.py` by file path via `importlib.util.spec_from_file_location`, while
    `test_run_live_smoke_match_detail.py` relies on the conftest's `sys.path` insert to do
    `from run_live_smoke import ...`.
  - `tests/scripts/` has no conftest of its own. `test_embed_schema.py` loads
    `scripts/embed_schema.py` directly via `importlib.util.spec_from_file_location`.
  Issue #158 tracks fixing this properly; until it ships, follow whichever existing pattern
  the neighboring test file in that directory already uses rather than inventing a new one.
- Isolation uses `unittest.mock` (23 of 28 files) and `monkeypatch` (11 of 28). `requests_mock`
  and `responses` are not dependencies (0 files) — don't introduce a new mocking library.
- Shared JSON fixtures live in `tests/fixtures/`. These are distinct from the live-eval fixtures
  in `eval/live_fixtures/`, which are refreshed by `eval/capture_live_fixtures.py`.
- Frontend tests are separate and not covered here: `siege_coach_frontend/tests/`, run by vitest.
