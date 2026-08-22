---
name: eval
description: Use when running the Siege Coach eval suite, checking the current eval score, or diagnosing failing/erroring eval cases in eval/cases.json or eval/live_cases.json.
---

# Eval

## Overview

Siege Coach has six eval suites, all run from the project venv at `venv/` (the system Python's `psycopg2` fails with a DLL load error — it's missing the native Postgres client libs the venv has):

| Suite | Command | Covers |
|---|---|---|
| SQL eval | `source venv/Scripts/activate && python eval/run_eval.py` | Text-to-SQL cases in `eval/cases.json` |
| Live smoke | `source venv/Scripts/activate && python eval/run_live_smoke.py` | Live-player path (`router.py` / `live_stats.py` / `live_client.py`) in `eval/live_cases.json` |
| Narration eval | `source venv/Scripts/activate && python eval/run_narration_eval.py` | Narration prose (`agents/narration.py`) scored against frozen inline rows in `eval/narration_cases.json` -- real `ask_model()` calls, no DB or fixtures (v3.49, issue #121) |
| Retrieval eval | `source venv/Scripts/activate && python eval/run_retrieval_eval.py` | Schema-chunk retrieval quality (`data/schema_context.py`'s `retrieve_chunk_ids()`) in `eval/retrieval_cases.json` -- pins question -> must-include `chunk_id`(s), real Voyage embed calls, checked before SQL generation runs at all (issue #17) |
| Router eval | `source venv/Scripts/activate && python eval/run_router_eval.py` | Intent classification (`router.py`'s `classify_intent()`) in `eval/router_cases.json` -- pins question -> expected `intent` plus `stat_type` on live cases, as a subset of the returned dict; real LLM calls, no SQL or live API underneath (issue #294) |
| API eval | `source venv/Scripts/activate && python eval/run_api_eval.py` | FastAPI endpoints (`siege_coach_backend/server.py`) in `eval/api_cases.json` -- TestClient in-process, all external boundaries mocked |

All six print a `PASS`/`FAIL: <reason>` line per case, a final score line, and save a timestamped JSON to `eval/results/`.

The SQL eval, live smoke, narration eval, retrieval eval, and router eval are the per-version suites. The API eval is **on-demand by design**
(decided in issue #159): it runs only when its surface changes, because `server.py` is stable
(untouched since the v3.28 restructure) and its two `ask` cases spend real LLM calls. Its absence
from a version's score line is the convention, not an oversight.

## When to run which

- Changed SQL generation (`siege_coach_backend/agents/sql.py`), `siege_coach_backend/dispatch.py`, or `eval/cases.json` → run the SQL eval.
- Changed `siege_coach_backend/router.py`, `siege_coach_backend/data/live_stats.py`, `siege_coach_backend/clients/r6data_client.py`, or `eval/live_cases.json` → run live smoke.
- Changed `CLASSIFY_SYSTEM_PROMPT` or anything else in `siege_coach_backend/router.py`, or `eval/router_cases.json` → run the router eval **as well as** live smoke. The router eval is the only suite that scores the scope boundary directly; live smoke covers the live path but cannot see a historical question wrongly refused.
- Changed `siege_coach_backend/server.py` or `eval/api_cases.json` → run the API eval.
- Changed `siege_coach_backend/agents/narration.py` or `eval/narration_cases.json` → run the narration eval.
- Changed `siege_coach_backend/data/schema_context.py`, `siege_coach_backend/data/schema_chunks.py`, or `eval/retrieval_cases.json` → run the retrieval eval.
- Unsure, or wrapping up a phase → run the SQL eval, live smoke, narration eval, retrieval eval, and router eval; add the API eval only if `server.py` or `eval/api_cases.json` changed since it last scored.
- Running any suite from a git worktree: prefix `PYTHONPATH="$PWD"` (from the worktree root) — the venv's editable install otherwise imports the MAIN checkout's `siege_coach_backend`, silently scoring the wrong code. Verify with `python -c "import siege_coach_backend; print(siege_coach_backend.__file__)"`.
- Only pass `--live` (real API canary cases) if the user explicitly asks — it spends real r6data quota.
- `--seed` on `run_eval.py` recomputes ground-truth `expected_answer` from `expected_sql` — safe to rerun, but only needed when a case's SQL or the underlying data changed.
- `--seed` on `run_live_smoke.py` re-seeds `local_db` (match-history) cases from the local replay tables — re-run it after ingesting new replays, then re-run the suite.

## Procedure

1. Run the relevant command(s) above.
2. **Headline scores need two runs.** If this run's score will be reported as a version's
   headline number (a CHANGELOG entry, closing a phase, or an issue's acceptance evidence), run
   the suite twice back-to-back on the same build and require identical scores. A single run
   cannot distinguish "correct" from "got a nondeterministic case's lucky side today" — v3.43's
   51/51 would have been unreportable on one run (issue #161: a case oscillated 9/11 vs 2/11
   across identical builds for multiple versions). Ad hoc diagnostic runs don't need this.
3. Report the score line(s) verbatim.
4. For every `FAIL` or `ERROR` case: state the case id, question, and the specific mismatch (expected vs. `agent_rows`/`agent_scores`/`agent_error`/`agent_explanation` from the printed output or the saved results JSON) with a one-line root-cause hypothesis. A case that fails in one back-to-back run but not the other is a nondeterminism bug in the case itself (ambiguous unit or phrasing, like #161) — file it, don't average over it.
5. Stop there. Per this project's "explain before doing" rule, propose the fix and let the user confirm before editing code — this skill diagnoses, it doesn't auto-fix.
6. Only touch `CHANGELOG.md` if this run is closing out a phase/version (per CLAUDE.md), not after every ad hoc run.
7. **CHANGELOG convention for the API eval:** version entries report SQL eval and live smoke
   scores. The API eval score appears only in versions where its trigger fired and it ran; when
   it didn't, the entry says "API eval not re-run — surface unchanged" (the v3.42+ wording)
   rather than omitting it silently.

## Common mistakes

- Running `--live` by default — burns real API quota for canary cases that exist to catch API drift, not everyday regressions.
- Treating a `SKIP` (no `expected_answer` yet) as a failure — it means `--seed` hasn't been run for that case.
- Fixing code immediately on a FAIL instead of reporting root cause first and waiting for confirmation.
- Running with the system Python instead of the venv — `import psycopg2` fails with `ImportError: DLL load failed while importing _psycopg` before any case runs.
