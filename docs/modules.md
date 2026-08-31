# Siege Coach — Module Guide

Source of truth: the code. Descriptions here stay at the "one job + key functions"
altitude on purpose — module *responsibilities* change far more rarely than their code.
If you change what a module is *for* (not just how it works), update this file in the
same commit.

See [`architecture.md`](architecture.md) for how these modules compose into the request
flow, and [`api-contract.md`](api-contract.md) for the wire shapes between backend and
frontend.

---

## 1. Backend layering

`siege_coach_backend/` is layered; imports only ever point downward. Agents never import
each other (they share code by both importing `agents/narration.py`'s helpers), and
nothing above the clients layer talks to an external system directly.

```mermaid
flowchart TD
    subgraph L1 ["Entry points"]
        CLI["cli.py"]
        SRV["server.py"]
    end
    subgraph L2 ["Orchestration"]
        DISP["dispatch.py"]
        ROUT["router.py"]
    end
    subgraph L3 ["Agents (one per answer type)"]
        SQL["agents/sql.py"]
        LIVE["agents/live.py"]
        EVAL["agents/evaluation_flow.py"]
        MDET["agents/match_detail.py"]
        CSIG["agents/coaching_signal.py"]
        NARR["agents/narration.py"]
    end
    subgraph L4 ["Data access"]
        CONN["data/connection.py"]
        SCTX["data/schema_context.py"]
        SCHC["data/schema_chunks.py"]
        LSTAT["data/live_stats.py"]
        LBUD["data/live_budget.py"]
        RING["data/replay_ingest.py"]
        RANKENR["data/rank_enrichment.py"]
    end
    subgraph L5 ["External clients (single doors)"]
        ANTH["clients/anthropic_client.py"]
        R6D["clients/r6data_client.py"]
        PRX["clients/proxy_client.py"]
        RECP["clients/rec_parser_client.py"]
    end
    subgraph L6 ["Pure logic / config"]
        IMP["domain/impact_score.py"]
        LOGC["config/logging_config.py"]
    end

    CLI --> DISP
    SRV --> DISP
    CLI --> LOGC
    SRV --> LOGC
    SRV --> RING
    DISP --> ROUT
    DISP --> SQL
    DISP --> LIVE
    DISP --> EVAL
    DISP --> MDET
    DISP --> CSIG
    DISP --> NARR
    DISP --> SCTX
    ROUT --> ANTH
    SQL --> CONN
    LIVE --> LSTAT
    LIVE --> ANTH
    EVAL --> IMP
    EVAL --> LSTAT
    EVAL --> RING
    EVAL --> NARR
    EVAL --> CONN
    MDET --> RING
    MDET --> NARR
    CSIG --> RING
    NARR --> ANTH
    SCTX --> CONN
    SCTX --> SCHC
    LSTAT --> R6D
    LSTAT --> LBUD
    LSTAT --> CONN
    LBUD --> CONN
    RING --> RECP
    RING --> CONN
    RING --> RANKENR
    RANKENR --> LSTAT
```

## 2. Backend modules

### Top level

| Module | One job | Key functions | Called by |
|---|---|---|---|
| `dispatch.py` | The orchestrator: classify, pick an agent, time it, log one summary line | `answer()`, `resolve_followup()` | `server.py`, `cli.py`, eval runners |
| `router.py` | The three-intent classifier (one LLM call → intent + 11 extracted fields), with deterministic playlist/mode/season_named backfill | `classify_intent()` | `dispatch.py` |
| `server.py` | FastAPI delivery: wraps `answer()` behind `/api/ask`, runs the welcome-flow validation + background ingest thread, exposes the standalone `/api/replay` fetch (outside `answer()`, ADR-0015), and mounts the built frontend at `/` when a build exists (`SIEGE_COACH_STATIC_DIR` or `siege_coach_frontend/dist`) | route handlers `ask()`, `setup()`, `ingest_status()`, `replay()`; `static_dir()`, `mount_static()` | uvicorn (the React UI's backend), `desktop.py` |
| `desktop.py` | Tauri sidecar entry point: joins a kill-on-close job, brings up the embedded Postgres when binaries are present, picks a free loopback port, writes it to `%LOCALAPPDATA%\SiegeCoach\port` (`SIEGE_COACH_DATA_DIR` overrides), serves `server.app` on `127.0.0.1`, stops Postgres on exit | `main()`, `start_embedded_postgres()`, `pick_free_port()`, `write_port_file()`, `data_dir()` | the Tauri shell |
| `embedded_pg.py` | Bundled Postgres as a child process: `initdb` on first run (trust auth, loopback only), `pg_ctl start/stop`, orphan takeover, create `siege_coach`, apply `db/schema.sql`, provision the read-only role by running `db/setup_agent_role.py` in-process, export `DATABASE_URL`/`AGENT_DATABASE_URL`. Binaries from `scripts/fetch_postgres_binaries.py` (zonky's trimmed EDB build: postgres, initdb, pg_ctl only) | `EmbeddedPostgres.bring_up()`, `stop()`, `default_bin_dir()` | `desktop.py` |
| `seed_restore.py` | First-run seed for the desktop build: reads `db/build_seed_dump.py`'s tar (per-table zstd COPY streams + manifest), refuses a manifest whose `format` is not `SEED_FORMAT`, TRUNCATEs the set, loads by named columns from the manifest with FK checks suspended, advances serial sequences, verifies row counts and every foreign key before committing, records which seed build it loaded in `seed_state`, publishes progress for `/api/bootstrap-status`. Runs in a background thread started by `desktop.py` when `needs_restore()` says so: a fresh database, one stamped with a different seed, or one with no stamp (seeded before stamping existed) | `needs_restore()`, `restore()`, `start_in_background()`, `status()`, `stamp()`, `fk_violations()`, `database_is_empty()` | `desktop.py`, `server.py` |
| `app_config.py` | `%LOCALAPPDATA%\SiegeCoach\config.json` (`SIEGE_COACH_DATA_DIR` overrides): the stored invite code, applied to `PROXY_INVITE_CODE` at sidecar start unless the environment already has one | `load()`, `save()`, `get_invite_code()`, `set_invite_code()`, `apply_to_env()`, `data_dir()` | `desktop.py`, `server.py` |
| `winjob.py` | Windows job object with kill-on-close so `postgres.exe` dies with the sidecar however the sidecar exits; no-op elsewhere | `assign_self_to_kill_on_close_job()` | `desktop.py` |
| `cli.py` | Terminal delivery: one question per invocation, prints per-variant output, verbose mode shows SQL/retries | `main()` | `python -m siege_coach_backend.cli` |

### `agents/` — one module per answer type

All five answering agents share the same contract: **never raise**; fold every failure
into `{"error": ...}` or empty rows (see ADR-0005).

| Module | One job | Key functions | Called by |
|---|---|---|---|
| `sql.py` | Generate/validate/execute LLM SQL against the historical dataset — the only LLM-SQL path in the project | `extract_sql()`, `validate_generated_sql()` (single SELECT/WITH only), `selects_only_literals()` (a `FROM`-less SELECT carries no data), `run_query()` (fresh read-only connection per statement), `build_retry_prompt()` | `dispatch.py` |
| `live.py` | Live player stats: fetch via `data/live_stats`, then LLM-select the relevant rows. For a no-season "stats" question, also fetches the `career_stats` all-time rollup as a supplemental candidate (issue #154) | `answer_live()`, `shape_live_rows()` (output validated row-by-row against input) | `dispatch.py` |
| `evaluation_flow.py` | Impact Score answers: deterministic scoring + LLM explanation prose | `answer_evaluation()` | `dispatch.py` |
| `match_detail.py` | Ingested-replay match questions: "last N matches" lists and single-match round-by-round detail | `answer_match_history()`, `answer_match_detail()` | `dispatch.py` (history), history hands off to detail |
| `coaching_signal.py` | Weakest map / first-shooter win rate / positioning / accuracy trend / recoil control — 100% local Postgres | `answer_coaching_signal()` | `dispatch.py` |
| `narration.py` | All coach-voice prose: row narration (additive, best-effort) and the richer explanation step | `narrate_rows()`, `run_explanation_model()`, `_attach_narration()` | `dispatch.py`, `evaluation_flow.py`, `match_detail.py` |
| `prompt_safety.py` | Strips match-detail kill-feed gamertag lines to a harmless charset at prompt-assembly time, before they reach the LLM | `sanitize_untrusted()` | `match_detail.py` |

### `clients/` — single doors to external systems

| Module | One job | Key functions | Called by |
|---|---|---|---|
| `anthropic_client.py` | The only module that talks to the Anthropic API; SDK retry/backoff config lives here | `ask_model()` | every LLM call site (see architecture.md §5) |
| `proxy_client.py` | HTTP transport to the hosted Siege Coach proxy (holds the vendor keys behind invite codes). Active only when `PROXY_URL` is set; `anthropic_client`, `schema_context`'s query embed and `r6data_client` each branch to it. Maps 401/429/426 to user-facing `ProxyInviteError`/`ProxyQuotaError`/`ProxyUpgradeError` and remembers a hard rejection so `answer()` refuses up front | `enabled()`, `post()`, `get()`, `blocked_reason()` | the three vendor seams, `dispatch.answer()` |
| `r6data_client.py` | Raw HTTP transport to r6data v2 (`public-api.arenyze.com`) — no caching, no budget knowledge; every call here spends real quota. One `/r6/api/v2/profile` call carries the `stats`/`account`/`banned`/`seasons`/`history` sub-objects (shape-identical to the old per-type v1 bodies, so each fetch function returns just its sub-object); `/r6/api/v2/operators` carries operator stats. One bounded retry on a `503 STATS_UPSTREAM_THROTTLED` | fetch functions per stat endpoint | `data/live_stats.py` only |
| `rec_parser_client.py` | The only module that imports the sibling r6-rec-parser; lazily imported so the app runs without it installed | `parse_match_local()` | `data/replay_ingest.py` only |

### `data/` — Postgres access and external-data orchestration

| Module | One job | Key functions | Called by |
|---|---|---|---|
| `connection.py` | Single source of truth for DB connections; `get_agent_conn()` is the locked-down one for LLM SQL (SELECT-only role, 15s timeout, read-only transaction) | `get_conn()`, `get_agent_conn()` | everything that touches Postgres |
| `schema_context.py` | RAG retrieval of schema chunks for the SQL prompt (Voyage embeddings, cosine ranked in-process, ADR-0017); falls back to `STATIC_SCHEMA_FALLBACK` (derived from `schema_chunks.CHUNKS`) when retrieval fails or returns nothing | `get_schema_context()` | `dispatch.py` |
| `schema_chunks.py` | The schema-description chunk texts — one source of truth for both the embedded RAG chunks (`scripts/embed_schema.py`) and the static fallback, so the two can't drift (issue #124) | `CHUNKS` | `schema_context.py`, `scripts/embed_schema.py` |
| `live_stats.py` | Orchestrates a live lookup: cache → budget → API call → cache update → normalize into flat rows. The only module that decides whether a real API call happens | `get_live_stats()` | `agents/live.py`, `agents/evaluation_flow.py`, `server.py` (gamertag validation), `data/rank_enrichment.py` |
| `replay_dir_detect.py` | Guesses the MatchReplay folder from Steam's `libraryfolders.vdf` and Ubisoft Connect's games dir; first existing folder wins, else None | `detect_replay_dir()` | `server.py` (`/api/setup-defaults`) |
| `live_budget.py` | r6data rate-limit ledger (40/min, 200/hr, 400/day — confirmed from the v2 API's response headers); refuses calls near a cap | atomic reserve/release functions | `data/live_stats.py` |
| `replay_ingest.py` | Everything replay: folder scanning, ingestion (via rec_parser_client), and the deterministic read APIs over ingested data | `sync_replays()`, `sync_replays_with_progress()`, `get_match_history()`, `get_match_detail()`, `get_coaching_signals()`, `derive_local_bursts()` | `server.py`, `cli.py`, the three replay-reading agents |
| `rank_enrichment.py` | Resolves each match participant's rank at match time from r6data's rank-points history, via `live_stats.py`'s cache/budget pipeline | `enrich_ranks()`, `resolve_rank_at_match()`, `find_unresolved_candidates()` | `data/replay_ingest.py`, `scripts/backfill_replay_ranks.py` |
| `replay_positions.py` | Per-round player position/yaw/lean/pitch extraction for the match replay viewer, merged onto the recording's own tick timestamps via `domain/position_frames.py`; reads the same `raw_response` `replay_ingest.py` already stores, no new ingestion, no LLM. Also joins the round's stored `replay_engagements` rows to those frames and shots, adding a clip window and the facts from `domain/engagement_facts.py` (ADR-0021), and reads the round's own `_census.shotRays.hitLink` for how many hits the parser could tie to a bullet, gated on `HIT_LINK_MIN_PARSER_VERSION` so a match parsed before the link existed never reads as zero-coverage. Never raises (ADR-0005): every failure folds into `{"available": False, "reason": ...}`, and an engagement failure folds into `[]` without disturbing the frames | `get_match_replay()`, `hit_link_coverage()`, `round_players_for_facts()`, `round_engagements()` | `server.py`'s `/api/replay/{match_id}/{round_number}` route — outside `dispatch.answer()` entirely (ADR-0015) — and `replay_ingest.get_match_detail()`, which shares the two helpers so the chat card's engagements equal the endpoint's |

### `domain/` and `config/`

| Module | One job | Key functions | Called by |
|---|---|---|---|
| `domain/impact_score.py` | Impact Score computation — pure functions, no DB/API/LLM, unit-testable in isolation | `score_operator()` and friends | `agents/evaluation_flow.py` |
| `domain/position_frames.py` | Merges the four independent per-player channels r6-rec-parser stores each round (position, yaw, lean, pitch) onto the union of their real tick timestamps, converting its countdown-clock convention to elapsed-ascending — pure functions, no DB/API/LLM, unit-testable in isolation. Every channel is held between its own samples and nothing is interpolated; lean and pitch key the union only where their value changes (ADR-0022) | `merge_native_channels()` | `data/replay_positions.py` |
| `domain/date_phrases.py` | Deterministic resolution of a raw date/time phrase ("yesterday", "last Tuesday") into a [start, end) datetime range, given an injected reference clock — pure functions, no DB/API/LLM, unit-testable in isolation | `resolve_date_phrase()` | `agents/match_detail.py` |
| `domain/recoil.py` | Burst segmentation (`BURST_GAP_SECS`) and per-burst angular metrics over r6-rec-parser's `shotRays`, pure functions, no DB/API/LLM | `segment_bursts()`, `burst_metrics()`, `unwrap_deg()` | `data/replay_ingest.py` |
| `domain/engagement_facts.py` | Deterministic facts for one two-player engagement (first sight in a facing cone, first shot, reaction, shots, distance, clip window) from native frames and attributed shots; pure functions | `engagement_facts()`, `in_view()`, `frame_at()` | `data/replay_positions.py` |
| `config/logging_config.py` | One-time stderr logging setup honoring `LOG_LEVEL` | `configure_logging()` | `cli.py`, `server.py` |

## 3. Frontend key modules (`siege_coach_frontend/src/`)

Only the logic-bearing modules are listed — presentational components (TopBar,
CenteredPrompt, the chart primitives under `components/charts/`) do what their names say.

| Module | One job | Notes |
|---|---|---|
| `api.js` | The only fetch layer — three functions mirroring the three endpoints | non-2xx → thrown `ApiError` |
| `App.jsx` | Owns all app state: profile (localStorage `sc-profile`), theme, the messages list | patches answers by message id, not position |
| `chatLogic.js` | Pure turn logic: what text goes in the chat bubble (`renderAnswer()`), what history gets resent (`buildHistory()`) | the precedence order is documented in api-contract.md §2 |
| `pollState.js` | Pure state machine for the ingest poll loop (continue/finish/error + failure counting) | extracted so the StrictMode-sensitive loop is unit-testable |
| `vizspec.js` | Turns an answer dict into a viz spec: evaluation → radar cards, else descriptors, else fallback | renders the newest *answered* message: a text-only answer gets an explicit empty-state card rather than resurrecting older cards (issue #208); only still-pending messages are skipped |
| `descriptors.js` | Per-answer-type card builders, keyed `live:{stat_type}` or `source` | the backend→frontend mapping table lives here |
| `fallback.js` | Generic cards for rows no descriptor claims (e.g. SQL results, replay match-history sub-shapes) | |
| `vizFormat.js`, `rankTiers.js`, `rankIcons.js`, `operatorIcons.js`, `weaponIcons.js`, `causeIcons.js`, `iconNames.js`, `echartsOptions.js` | Formatting helpers, rank-points → tier name (`rankTiers.js`) and → season-aware tier+badge-icon (`rankIcons.js`, what `descriptors.js` actually calls), operator name → vendored icon URL (`operatorIcons.js`), weapon name → vendored icon URL (`weaponIcons.js`, mirrors `operatorIcons.js`), kill cause (weapon, gadget, unique ability or melee) → icon URL, searching weapons then the scraped gadget set then a hand-authored melee icon (`causeIcons.js`), shared name-normalization logic used by all the icon lookups (`iconNames.js`), card spec → ECharts options | all pure, all unit-tested |
| `InviteCodeCard.jsx` | First-run (and change-code) screen for the desktop build: one field, verified and stored through `/api/invite-code`; `App.jsx` gates on `needsInviteCode(appConfig)` and `TopBar` offers "Invite code" to change it later | |
| `WelcomeCard.jsx` | The setup flow: field validation display, ingest polling (via `pollState.js`), handoff to chat; holds the form behind a progress bar while the desktop build's first-run seed restores (`bootstrapStatus.js`); the "Try it with example data" button starts the app as GreasyJam with no `/api/setup` call (`exampleProfile.js`) | proceeds to chat on ingest `done` *or* `error` |
| `exampleProfile.js`, `bootstrapStatus.js` | Pure helpers: the example profile (`{gamertag: 'GreasyJam', replayDir: null, example: true}`), form prefill that never leaks the example identity, and the first-run restore progress/label logic | unit-tested |
| `firstPerson.js` | Pure geometry for the clip's first-person panel: which players fall inside the focal player's field of view, their on-screen box placed by real pitch from ground distance and height difference (dimmed or dropped when a floor or wall is likely between), and where each fired bullet lands relative to the level crosshair. Measures bearing and range from `cameraPosition()`, the character root shifted sideways while leaning, not the root itself. Tags each target `visible`/`occluded`/`uncertain` via `lineOfSight.js` | reads the frames and shot rays the map already draws; `FirstPersonView.jsx` only renders what it returns |
| `lineOfSight.js` | Line-of-sight for the first-person panel, read off the calibrated per-floor blueprints already shipped for the map view: Ubisoft draws solid walls as white strokes and breakable walls as yellow, so a rasterized mask plus a segment walk counts what stands between two players. Blueprints are pristine, so evidence from the round outranks them: a target the focal player hit, or the victim of the engagement being viewed, stays visible whatever the geometry says. Uncalibrated maps and cross-floor pairs return `uncertain` rather than a guess | `firstPerson.js`'s `visibleTargets()`; masks are cached per map and floor, crossings cached on quantized world cells |
| `VizPanel.jsx` / `ChatColumn.jsx` | Render the viz spec / the message list + input | |

## 4. The hosted proxy (`siege_coach_proxy/`)

The one hosted component of the desktop distribution (ADR-0018). Separate deployable, shares
no code with the backend beyond conventions.

| Module | Responsibility | Key entry points |
|---|---|---|
| `app.py` | FastAPI service: `X-Invite-Code` auth, `X-App-Version` gate (426), per-code daily token and r6data caps (429 with `resets_at`), the shared r6data minute/hour/day budget, model whitelist, and the three passthroughs `POST /v1/ask-model`, `POST /v1/embed`, `GET /v1/r6data` plus `GET /v1/health` and `GET /v1/whoami` | route handlers |
| `store.py` | SQLite: `invite_codes`, per-code per-day `usage`, `r6data_buckets` | `Store.create_code()`, `revoke_code()`, `usage_today()`, `add_usage()`, `try_reserve_r6data()` |
| `admin.py` | CLI: `new-code`, `list`, `revoke`, `usage` | `python -m siege_coach_proxy.admin` |

## 5. Supporting directories

- **`brand/`** — the Inkscape logo sources. Nothing at runtime reads them; they are the
  input to `scripts/build_brand_assets.py`, which derives every committed mark from them.
  Edit these, never the derived SVGs.
- **`db/`** — `schema.sql` (idempotent, re-runnable in full — the project's "migration
  framework", see ADR-0008) and `load.py` (CSV → Postgres loader for the encyclopedia +
  ranked dump).
- **`eval/`** — six scored suites: `cases.json`/`run_eval.py` (historical),
  `live_cases.json`/`run_live_smoke.py` (live, frozen fixtures + `--live` canaries),
  `narration_cases.json`/`run_narration_eval.py` (narration prose, real `ask_model` calls
  against frozen inline rows -- no DB, no fixtures dir), and `retrieval_cases.json`/
  `run_retrieval_eval.py` (schema-chunk retrieval quality, real Voyage embed calls against
  `schema_embeddings` -- pins question -> must-include `chunk_id`(s), checked before the
  SQL-generation step runs at all; issue #17), and `router_cases.json`/`run_router_eval.py`
  (intent classification, real `classify_intent()` calls -- pins question -> expected `intent`
  and, on live cases, `stat_type`, as a subset of the returned dict rather than the whole of it;
  issue #294) all run per-version; `api_cases.json`/
  `run_api_eval.py` (FastAPI endpoints, fully mocked) is on-demand, run when `server.py` or
  its cases change (issue #159). Plus fixture capture tooling. Per-version scores are
  recorded in CHANGELOG.md.
  `eval_helpers.py` holds what the runners share rather than one suite importing another's
  internals (issue #13): `run_sql`, the `check_*` scorers, `_norm`, `_load_fixture`,
  `json_default` (Decimal → number, date → ISO, so seeded ground truth is never stringified —
  issue #10) and `frozen_live_api()`, the context manager that swaps the r6data fetchers for
  frozen fixtures *and* suppresses the cache/budget writes an eval run must not perform
  (issue #11).
- **`scripts/`** — dev-server launchers and one-time utilities (`embed_schema.py`
  populates `schema_embeddings`; `backfill_replay_map.py` and `backfill_rank_tiers.py`
  apply issue #169's map-name resolution and rank-tier bridge to existing rows;
  `normalize_round_performance.py` performs issue #170's rebuild-and-swap of
  `round_performance` into a normalized table behind a view, per ADR-0013). All three
  are safely re-runnable and no-op once applied. Separately, `build_brand_assets.py`
  derives the committed logo SVGs from the Inkscape sources in `brand/`, and
  `build_app_icons.py` rasterizes the Windows app icons from those SVGs with headless
  Chrome; both overwrite their outputs and are run only when the artwork changes.
- **`tests/`** — pytest; mirrors `siege_coach_backend/`'s package structure
  (`tests/agents/`, `tests/clients/`, `tests/data/`, ...). Frontend logic tests are
  vitest, colocated as `*.test.js` next to their modules.
