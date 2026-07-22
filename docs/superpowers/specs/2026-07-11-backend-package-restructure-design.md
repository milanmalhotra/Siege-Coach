# Design: Backend Package Restructure (#26, #28, #30)

**Date:** 2026-07-11
**Status:** Shipped in v3.28
**Origin:** architecture review 2026-07-10, issues #26 (package restructure), #28 (consolidate
9 duplicated `get_conn()` definitions), #30 (split `agent.py`'s god module) — folded into one
branch since #26 touches every import site in the repo regardless, and #30's own issue text says
it's "best done after the package restructure so the moves land in the new layout once."

## Problem

`agent/` has no `__init__.py`; every module imports every other module as a bare top-level name
(`from model import ask_model`, `import agent`). `tests/conftest.py` and four `eval/` scripts
each `sys.path.insert` their way to `agent/`. `uvicorn` must be launched from inside `agent/`.
Module names (`agent`, `model`, `server`, `router`, `evaluation`) are collision magnets against
any future dependency exposing the same top-level name, and the cost compounds with every new
module.

Separately, `get_conn()` is defined 9 byte-identical times across `agent/`, `db/`, and `eval/`
(confirmed identical by inspection — same one-liner body in every copy). Any future connection
change (SSL params, pooling, the read-only role from #24) must be made 9 times and one will be
missed — it already almost was, since #24 added a 10th connection helper (`get_agent_conn()`)
only in `agent.py`.

Separately again, `agent/agent.py` (916 lines) holds the dispatcher, seven system prompts, the
entire evaluation-answer orchestration, live/match-detail/SQL answer paths, shaping/narration,
DB helpers, and the CLI — cohesion has been decaying as every new answer path (live, match
detail, evaluation) adds more to one file.

Once actually reorganizing, a flat `helpers/` bucket for "everything that isn't `agents/`" turned
out to hide real distinctions on inspection: some of those modules are external-API clients
(`model.py`, `live_client.py`), some are Postgres-facing data access (`live_stats.py`,
`live_budget.py`, `replay_ingest.py`, `schema_context.py`), and one (`evaluation.py`, the Impact
Score scorer) is pure computation with zero I/O. Those are different tiers with different
testing/mocking needs, and naming them separately makes each file's role legible without reading
its body.

## Goals

- Rename `agent/` → `siege_coach_backend/`, `frontend/` → `siege_coach_frontend/`, make the
  backend a real installable Python package (`__init__.py`, `pyproject.toml`,
  `pip install -e .`), delete every `sys.path.insert` hack.
- Organize the package into tiers that name what each module actually does: entrypoints/
  orchestration, `agents/` (answer-path handlers), `clients/` (external API gateways), `data/`
  (Postgres-facing access), `domain/` (pure computation), `config/`.
- Split `agent.py` along those same lines — `answer()`'s dispatch logic, each answer path, and
  the CLI each get their own file.
- Consolidate the 9 duplicated `get_conn()` definitions (plus `get_agent_conn()`) into
  `siege_coach_backend/data/connection.py`.
- Mirror the new source layout in `tests/` (splitting test files that now span multiple new
  modules), and fix two adjacent repo-hygiene issues found while doing this: an 11MB fixture
  (`_replay_response.json`) tracked loose at the repo root, and `db/`/`eval/`'s own `get_conn()`
  copies and `sys.path` hacks.
- Zero behavior change. Every function keeps its exact signature, return value, and logic —
  this is a pure move-and-rename plus import-path updates. All three eval suites re-run
  unchanged at the end as the proof, same as every prior version in this project.

## Non-goals

- **#31 (schema-chunk drift tripwire) ships as its own separate, small PR.** It's a new
  correctness test, not a restructure — bundling it would mix "nothing changed but paths" with
  "here's new test logic" in one diff, making both harder to review independently.
- **`replay_ingest.py` is moved as one file, not split further.** It's large (701 lines,
  ingestion I/O + pure derivation + query functions) and arguably could be decomposed, but that's
  a distinct scope decision nobody has made yet — not a side effect of a rename.
- **No behavior, prompt, or logic changes of any kind.** Not the place to also fix a bug or
  tweak a prompt noticed along the way — file it as an issue instead (matching this project's
  established convention).
- **`db/` and `eval/` keep their current flat top-level layout.** They're already cohesive,
  single-purpose directories; only their internal `get_conn()` calls and `sys.path` hacks change,
  not their file lists or locations. (`db/`'s own future reorganization into a migrations ledger
  is issue #32, explicitly "Phase D, later" — not this branch.)
- **No dependency changes.** `requirements.txt` stays the dependency source of truth; the new
  `pyproject.toml` exists purely to make the package installable/importable (name + package
  discovery), not to duplicate or replace dependency declarations.

## Design

### 1. Directory renames

- `git mv agent siege_coach_backend` (git tracks as a rename, preserving blame/history).
- `git mv frontend siege_coach_frontend`. Two touch points confirmed by grep: `CLAUDE.md`'s two
  mentions of `frontend/`. `frontend/package.json`'s `"name": "siege-coach-frontend"` field and
  `vite.config.js` don't hardcode the directory path, so nothing else needs to change there.
  This rename has no technical motivation (Node/Vite doesn't have Python's flat-namespace
  collision problem) — it's purely for naming symmetry across the repo, a deliberate choice.

### 2. Package internal structure

```
siege_coach_backend/
    __init__.py
    cli.py                 # main() -- CLI entrypoint (was agent.py's bottom section)
    server.py               # FastAPI app -- unchanged content, just moved
    dispatch.py              # answer(), _log_answer_summary(), resolve_followup(),
                              #   FOLLOWUP_RESOLUTION_SYSTEM_PROMPT -- the orchestrator:
                              #   classify -> pick an agent -> time it
    router.py                # classify_intent() -- moved as-is. Peer to dispatch.py, not
                              #   nested under agents/, since it classifies but doesn't itself
                              #   produce a final answer

    agents/                    # one module per "answer this question" path
        __init__.py
        sql.py                    # historical/SQL path: SYSTEM_PROMPT, extract_sql,
                                   #   validate_generated_sql, run_query, build_retry_prompt
        evaluation_flow.py         # Impact Score explanation orchestration: answer_evaluation
                                   #   and its LLM/guard helpers (_explain_evaluation,
                                   #   _pick_payload, _missing_operator_names,
                                   #   _ensure_all_operators_named, _explain_roster_evaluation,
                                   #   _single_operator_response, _fetch_operator_roles,
                                   #   _run_explanation_model, weakness/side keyword helpers,
                                   #   EVALUATION_EXPLANATION_SYSTEM_PROMPT,
                                   #   ROSTER_EVALUATION_EXPLANATION_SYSTEM_PROMPT)
        live.py                    # live-stats path: SHAPE_SYSTEM_PROMPT, shape_live_rows,
                                   #   answer_live
        match_detail.py             # match_detail/match_history path: answer_match_detail,
                                   #   answer_match_history, _explain_match_detail,
                                   #   MATCH_DETAIL_EXPLANATION_SYSTEM_PROMPT
        narration.py                 # shared by all agents above: narrate_rows, _canonical,
                                   #   _attach_narration, NARRATION_SYSTEM_PROMPT/MAX_ROWS/
                                   #   MAX_CHARS

    clients/                    # external HTTP API gateways -- no business logic
        __init__.py
        anthropic_client.py          # ask_model() (renamed from model.py -- names what it wraps)
        r6data_client.py              # renamed from live_client.py, same reason

    data/                          # Postgres-facing data access
        __init__.py
        connection.py                  # get_conn()/get_agent_conn(), consolidated (#28)
        live_stats.py                   # moved as-is (composes r6data_client + cache + budget)
        live_budget.py                   # moved as-is
        replay_ingest.py                  # moved as-is, not further split
        schema_context.py                  # moved as-is (RAG retrieval query)

    domain/                          # pure computation, zero I/O
        __init__.py
        impact_score.py                    # renamed from evaluation.py -- avoids sitting next
                                   #   to agents/evaluation_flow.py under a near-identical name;
                                   #   "Impact Score" is this feature's actual name elsewhere in
                                   #   the project (CHANGELOG, CLAUDE.md)

    config/
        __init__.py
        logging_config.py                    # moved as-is
```

`embed_schema.py` is **not** part of the runtime package — confirmed by grep that no runtime
module imports it; it's a standalone one-time indexing script (`python embed_schema.py` populates
the `schema_embeddings` pgvector table) in the same category as `db/`'s setup scripts. It moves to
`scripts/embed_schema.py` alongside the existing `scripts/dev.ps1`/`dev-backend.ps1`, updated to
import `get_conn` from the installed package instead of defining its own.

### 3. Test layout (mirrors the source layout above)

`tests/fixtures/_replay_response.json` (moved from repo root; one path-join update in
`test_replay_ingest.py`).

| Current file | New location | Note |
|---|---|---|
| `test_agent_evaluation.py` (25 tests) | `tests/agents/test_evaluation_flow.py` | |
| `test_agent_match_history.py` (12) | `tests/agents/test_match_detail.py` | |
| `test_agent_narrate_rows.py` (14) | `tests/agents/test_narration.py` | |
| `test_agent_season_playlist.py` (9) | `tests/agents/test_live.py` | tests `agent.answer_live` |
| `test_agent_guardrails.py` (9) | **splits**: SQL-validation/`run_query` tests →
  `tests/agents/test_sql.py`; `get_conn`/`get_agent_conn` tests → `tests/data/test_connection.py` | the only file needing an actual content split, confirmed by checking which specific names (`agent.get_conn`, `agent.get_agent_conn` vs. `agent.run_query`, `agent.validate_generated_sql`) each test references |
| `test_agent_resolve_followup.py` (5) + `test_agent_default_username.py` (3) | merge into `tests/test_dispatch.py` | both test `agent.answer`/`resolve_followup`, moving to `dispatch.py` |
| `test_router.py` | `tests/test_router.py` | unchanged, `router.py` stays top-level |
| `test_server.py` | `tests/test_server.py` | unchanged |
| `test_logging.py` | `tests/test_logging.py` | unchanged — already a cross-cutting test spanning several modules by design (see its own docstring) |
| `test_model.py` | `tests/clients/test_anthropic_client.py` | |
| `test_live_stats.py` | `tests/data/test_live_stats.py` | |
| `test_replay_ingest.py` (56 tests) | `tests/data/test_replay_ingest.py` | |
| `test_evaluation.py` | `tests/domain/test_impact_score.py` | |
| `test_load.py`, `test_load_encyclopedia_from_api.py`, `test_backfill_engagement_outcomes.py`, `test_backfill_map_ids.py`, `test_setup_agent_role.py` | `tests/db/` (new subdir, mirrors `db/`) | test standalone `db/` scripts, not the package |
| `test_run_live_smoke.py`, `test_run_live_smoke_match_detail.py` | `tests/eval/` (new subdir, mirrors `eval/`) | test the eval harness scripts |

`tests/conftest.py`'s two `sys.path.insert` lines are deleted entirely — the editable install
makes `siege_coach_backend` importable from anywhere, and `db`/`eval` scripts under test are
reached via `sys.path.insert(0, str(ROOT / "db"))`-style additions scoped to just those new
`tests/db/`/`tests/eval/` subdirectories' own local `conftest.py` files (since `db/` and `eval/`
scripts themselves aren't part of the installable package).

### 4. Packaging

New minimal `pyproject.toml` at repo root:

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

`requirements.txt` is untouched and remains the dependency source of truth (`pip install -r
requirements.txt` still installs `anthropic`, `psycopg2-binary`, etc.). After this change, project
setup becomes two commands: `pip install -r requirements.txt` then `pip install -e .` (the second
one is new — it's what makes `import siege_coach_backend` work from any cwd without `sys.path`
hacks).

### 5. Import migration

Absolute imports throughout: `from siege_coach_backend.clients.anthropic_client import ask_model`,
`import siege_coach_backend.agents.sql as sql`, etc. — consistent whether the import site is
inside the package, in `tests/`, `eval/`, or `db/`. No relative imports (`from .model import
ask_model`) even for intra-package references, so every import statement in the repo looks the
same regardless of where it's written from — simpler to grep, no relative/absolute mixing to
reason about.

`db/*.py` and `eval/*.py` scripts: delete their local `get_conn()` definitions and `sys.path`
hacks, add `from siege_coach_backend.data.connection import get_conn`. Confirmed exact scope: 3
duplicate `get_conn()` definitions outside the package (`db/load.py`, `eval/run_eval.py`,
`eval/run_live_smoke.py`) and 6 `sys.path.insert(0, str(ROOT / "agent"))` call sites across
`eval/capture_live_fixtures.py`, `eval/run_api_eval.py`, `eval/run_eval.py` (1),
`eval/run_live_smoke.py` (3).

### 6. Dev scripts and docs

- `scripts/dev-backend.ps1`: remove `Set-Location (Join-Path $repoRoot "agent")`; change
  `uvicorn server:app` to `uvicorn siege_coach_backend.server:app`, run from repo root instead.
- `scripts/dev.ps1`: update its `frontend` path reference to `siege_coach_frontend`.
- `CLAUDE.md`: update the tech-stack table's backend-server row (new run command), the file map
  (new directory tree), and the "Backend server"/"Frontend" rows' directory names.

### 7. Testing / verification

- Full pytest suite must stay green throughout — this is the safety net for a change with zero
  intended behavior difference. Run after every meaningful chunk of the move (not just at the
  end), since a botched import path fails loudly (`ImportError`) rather than silently.
- All three eval suites (`eval/run_eval.py`, `eval/run_live_smoke.py`, `eval/run_api_eval.py`)
  re-run at the end, unchanged scores expected (49/49, 33/33, 7/7) — same standard as every prior
  version.
- Manual spot-check: `pip install -e .` from a clean venv state, run the CLI
  (`venv/Scripts/python -m siege_coach_backend.cli "your question here"` — `cli.py` keeps the
  same `if __name__ == "__main__": main()` guard `agent.py` has today, invoked with `-m` instead
  of a file path since it's now an importable module) and the FastAPI server
  (`uvicorn siege_coach_backend.server:app --reload --port 8000` from repo root) to confirm both
  entrypoints actually work post-restructure, not just that imports resolve.

## Files touched (summary)

- Renamed: `agent/` → `siege_coach_backend/` (with internal reorganization into `agents/`,
  `clients/`, `data/`, `domain/`, `config/` subpackages), `frontend/` → `siege_coach_frontend/`.
- New: `pyproject.toml`, `siege_coach_backend/__init__.py` and one per subpackage,
  `siege_coach_backend/dispatch.py` (extracted from `agent.py`), `siege_coach_backend/cli.py`
  (extracted from `agent.py`), `siege_coach_backend/data/connection.py` (consolidated from 9
  duplicates), `scripts/embed_schema.py` (moved from `agent/embed_schema.py`).
- Moved/renamed within the package: every other current `agent/*.py` file, per the table in
  Section 2.
- Test files: reorganized into `tests/agents/`, `tests/clients/`, `tests/data/`, `tests/domain/`,
  `tests/db/`, `tests/eval/` per the table in Section 3, with `tests/test_agent_guardrails.py`
  split across two new locations.
- Modified (imports only, no logic changes): every `db/*.py` and `eval/*.py` script.
- Moved: `_replay_response.json` → `tests/fixtures/_replay_response.json`.
- Modified: `scripts/dev.ps1`, `scripts/dev-backend.ps1`, `CLAUDE.md`.
- CHANGELOG.md entry on completion (next version number after v3.27 — check the file's current
  top entry at merge time, don't assume).
