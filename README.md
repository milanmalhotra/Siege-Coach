# Siege Coach

A natural-language analytics agent over Rainbow Six Siege match stats. Ask it a question in
plain English, about historical ranked data, a live player's current stats, or your own local
match replays, and it routes to the right data source, runs a real query, and answers with
actual numbers plus a short coach-voice explanation.

The LLM classifies the question, picks rows, and phrases prose. It never computes a value.
Every number in an answer comes from deterministic Python or a SQL view.

**Current status (v3.68):**

| Check | Result | Last run |
|-------|--------|----------|
| Historical eval (`eval/cases.json`) | 52/52 (100%) | v3.68 |
| Live-player smoke eval (`eval/live_cases.json`) | 46/46 fixtures (`--live` canaries not re-run) | v3.68 |
| Narration eval (`eval/narration_cases.json`) | 9/9 (100%) | v3.68 |
| Router eval (`eval/router_cases.json`) | 65/65 (100%) | v3.67 |
| Retrieval eval (`eval/retrieval_cases.json`) | 13/13 (100%) | v3.67 |
| API eval (`eval/api_cases.json`) | 10/11, one stale expectation (#309) | v3.68 |
| pytest | 1244 passed, 1 skipped | v3.68 |
| vitest | 354/354 | v3.68 |
| ESLint | clean | v3.68 |

Each eval suite is re-run when the surface it covers changes, and the version that ran it is
recorded. `CHANGELOG.md` has the full version-by-version progression from the v1 baseline
(3/5) to here, including the versions where the score went down and why.

**Data sources:**
- [Rainbow Six Siege Encyclopedia](https://www.kaggle.com/datasets/ektarr/rainbow-six-siege-encyclopedia) (CC BY-SA 4.0), operators, weapons, maps, ranks, seasons
- [Rainbow Six Siege S5 Ranked Dataset](https://www.kaggle.com/datasets/maxcobra/rainbow-six-siege-s5-ranked-dataset), Season 5 (2017) historical match data, labeled as historical throughout the app
- The r6data live stats API (v2, served from `public-api.arenyze.com`), for current player rank, operator stats, and seasonal history
- Local `.rec` match replay files, parsed by a companion project ([r6-rec-parser](#local-replay-ingestion-optional)), for per-round shot, kill, and engagement detail from your own matches

---

## Example

```
$ python -m siege_coach_backend.cli "Which operator had the most wins on Clubhouse?"

Question: Which operator had the most wins on Clubhouse?

[SQL attempt 0]
SELECT o.name, COUNT(*) AS wins
FROM round_performance rp
JOIN operators o ON rp.operator_id = o.id
JOIN maps m ON rp.map_id = m.id
WHERE m.safename = 'clubhouse'
  AND rp.haswon = TRUE
GROUP BY o.name
ORDER BY wins DESC
LIMIT 1;

Jäger had the most wins on Clubhouse with 8,845 wins. Keep fragging out with that ADS,
it's clearly working well for your team!
```

The same question flows through the React chat UI, which renders the answer alongside any
relevant chart (via ECharts) instead of a terminal transcript. The CLI is single-turn; the
chat UI additionally resolves conversational follow-ups.

---

## Architecture

```
user question
  -> resolve_followup()   (chat UI only, in server.py: rewrites a conversational
                           follow-up into a standalone question before answer() runs)
  -> classify_intent()    -> one of three intents:

     "historical"   -> RAG-retrieved schema chunks (Voyage embeddings, cosine-ranked
                       in process) -> Claude generates SQL -> Postgres executes it as a
                       SELECT-only role -> retry loop feeds the error back on failure

     "live_player"  -> stat_type dispatches to one of four agents:
                       - evaluation      -> deterministic Impact Score plus a narrow LLM
                                            explanation (skips the narration pass)
                       - coaching signal -> deterministic lookups over replay-derived data
                       - match_history   -> 100% local Postgres (your ingested replays)
                       - anything else   -> r6data v2 API plus a 24h cache, LLM row selection

     "out_of_scope" -> fixed refusal, no LLM call beyond classification

  -> narrate_rows()   additively attaches 1 to 3 sentences of coach-voice prose to any
                      rows-type answer (best-effort; never blocks the underlying answer)
  -> returned to the CLI or the chat UI
```

Every live-data function follows the same contract: never raise, fold every failure mode into
an empty result or an `{"error": ...}` dict (ADR-0005).

LLM-generated SQL runs as a separate Postgres role that holds `SELECT` on exactly the tables
the RAG chunks expose, so the replay tables, the live cache, and the embeddings stay
unreadable even if the prompt-level guardrail is defeated (`db/setup_agent_role.py`).

**Schema:** reference tables (`operators`, `weapons`, `operator_weapons`, `operator_abilities`,
`operator_gadgets`, `maps`, `ranks`, `rank_tiers`, `seasons`), the historical plane
(`round_performance_data` plus its `rp_*` lookup tables, exposed as the `round_performance`
view), the live plane (`live_stats_cache`, `live_api_usage`), the local replay plane
(`ingested_replays`, `replay_matches`, `replay_operator_round_stats`, `replay_engagements`,
`replay_player_ranks`), and `schema_embeddings` for RAG retrieval. Full definition:
`db/schema.sql`.

**Deeper documentation** (Mermaid diagrams throughout):

- [`docs/architecture.md`](docs/architecture.md), system context, the four data planes, the desktop distribution, the full request flow, and every LLM call site with its validation guard
- [`docs/api-contract.md`](docs/api-contract.md), each endpoint and every answer-payload variant the frontend switches on
- [`docs/modules.md`](docs/modules.md), backend layering diagram and per-module responsibilities
- [`docs/schema.md`](docs/schema.md), database ER diagrams
- [`docs/proxy-deploy.md`](docs/proxy-deploy.md), runbook for the hosted proxy on Fly.io (deploy, invite codes, key rotation)
- [`docs/adr/`](docs/adr/README.md), architecture decision records for the twenty decisions that shaped the codebase

---

## Tech stack

| Thing | Choice |
|-------|--------|
| Language | Python (backend), JS/React (frontend), Rust shell (desktop) |
| Database | PostgreSQL (schema-chunk embeddings stored as float arrays, ranked in-process) |
| LLM | Claude via the Anthropic API; Voyage for embeddings |
| Backend server | FastAPI (`siege_coach_backend/server.py`) |
| Frontend | React + Vite chat UI with ECharts (`siege_coach_frontend/`) |
| Desktop | Tauri 2 shell over a PyInstaller-frozen backend and an embedded PostgreSQL 17 (`siege_coach_desktop/`) |
| Hosted proxy | FastAPI on Fly.io, holds the vendor keys behind per-tester invite codes (`siege_coach_proxy/`) |
| Eval | Hand-rolled JSON cases and runner scripts, six suites (`eval/`) |
| Tests | pytest (backend), vitest (frontend pure-logic modules) |

---

## Desktop build (for testers)

Siege Coach also packages as a Windows installer: a Tauri window around the full backend, with
its own embedded PostgreSQL, a bundled example dataset, and the hosted proxy making the vendor
calls, so a tester needs an invite code rather than API keys. First launch spends about a
minute restoring the seed database behind a progress screen; after that it starts in seconds.
An "example data" mode explores the app as a sample player with no gamertag or replay folder.

**No installer is published yet.** The build is functional but has not been cut as a GitHub
Release. Until then, use the from-source setup below. `docs/adr/0019-tauri-desktop-packaging.md`
and `docs/adr/0020-first-run-seed-with-example-data.md` cover how it is put together.

---

## Setup

**Prerequisites:** Python 3.14+, Node 18+, PostgreSQL with `psql` on PATH.

Python 3.14 is required because the optional replay-parsing dependency uses the stdlib
`compression.zstd` module.

```bash
# 1. Install backend dependencies
pip install -r requirements.txt

# 2. Create the database and schema
createdb siege_coach
psql siege_coach < db/schema.sql

# 3. Configure environment
cp .env.example .env
# Edit .env: set DATABASE_URL, AGENT_DATABASE_URL, ANTHROPIC_API_KEY, VOYAGE_API_KEY.
# R6DATA_API_KEY and R6_REPLAY_DIR are only needed for the live-player and replay features.

# 4. Provision the SELECT-only role that LLM-generated SQL runs as
python db/setup_agent_role.py

# 5. Load data (encyclopedia plus 1 ranked file, about 940 MB;
#    pass --all for the full 22-file, ~20 GB dataset)
python db/load.py

# 6. Embed the schema chunks used for RAG retrieval (one-time)
python scripts/embed_schema.py

# 7. Run the agent on a question
python -m siege_coach_backend.cli "Which operator had the most wins on Clubhouse?"
```

### Scoring the eval suites

```bash
python eval/run_eval.py            # historical: RAG + generated SQL against Postgres
python eval/run_live_smoke.py      # live-player: frozen fixtures (add --live for real API canaries)
python eval/run_narration_eval.py  # narration prose against frozen inline rows
python eval/run_retrieval_eval.py  # schema-chunk retrieval quality, checked before SQL generation
python eval/run_router_eval.py     # intent classification, checked before anything downstream runs
python eval/run_api_eval.py        # FastAPI endpoints, fully mocked
```

The first five are per-version. The API eval runs on demand, when `server.py` or
`eval/api_cases.json` changes.

### Running the chat UI

```bash
# Backend (from repo root)
uvicorn siege_coach_backend.server:app --reload --port 8000

# Frontend (from siege_coach_frontend/)
npm install
npm run dev
```

The UI lands on http://localhost:5173 and talks to the backend on :8000. On Windows,
`powershell -File scripts\dev.ps1` starts both: it waits for the backend to answer on :8000
before starting Vite, and writes the backend's output to `logs/backend.out.log` and
`logs/backend.err.log` rather than a separate console.

### Local replay ingestion (optional)

Parsing your own local `.rec` match replay files (for the `match_history` and coaching-signal
features) depends on a separate, private companion project, **r6-rec-parser**. It is referenced
in `requirements.txt` as an editable sibling install (`-e ../r6-rec-parser`) and is **commented
out by default**, so the repo installs standalone. Uncomment that line only if you have that
project cloned alongside this one. The historical and live-player features do not need it.

---

## Eval progression

`CHANGELOG.md` has the full version-by-version history. Highlights:

| Version | Approach | Score |
|---------|----------|-------|
| v1 | Full schema in every prompt (deliberately naive baseline) | 3/5 (60%) |
| v2 | Schema retrieval via RAG instead of a full-schema prompt | 3/5 (60%) |
| v2.2 | Expanded to 20 eval cases | 18/20 (90%) |
| v3.x | Self-correcting SQL retry loop, live-player data, replay ingestion, chat UI | see `CHANGELOG.md` |
| v3.21 to v3.22 | Ground-truth audit found the eval had been scoring against wrong data | 49/49 after correction |
| v3.49 / v3.57 | Narration and retrieval added as the fourth and fifth suites | 8/8 and 13/13 |
| v3.65 | Desktop installer, hosted proxy, example data | 52/52 historical, all five suites green |
| v3.67 (current) | Router eval added as the sixth suite; classifier scope boundary fixed | 52/52 historical, 65/65 router, all six suites green |

The interesting entries are the ones where a score moved for a reason: v3.22 (the eval was
green against silently wrong ground truth), and v3.55 (fixing the read side dropped the eval
52/52 to 39/52 until the data was re-seeded).

---

## Known gaps and what's next

Work is tracked in GitHub Issues, grouped under epics and prioritized P0 to P3. Currently open
and worth knowing about:

- Player-scoped questions with an unsupported slice (weapon class, map win-rate comparison) get
  shoehorned into the nearest `stat_type` instead of an honest "can't answer" (#224)
- Ordinal follow-ups ("two matches ago") can resolve to a different match across consecutive
  turns (#223)
- Desktop robustness items from the v3.65 review: single-instance guard, embedded Postgres
  auth, checksum pinning for the Postgres download (#248, #249)
- Background rank enrichment can starve foreground live queries (#186)
- Publish r6-rec-parser, or vendor the parts Siege Coach needs, so the replay features install
  standalone

---

## License and attribution

Siege Coach is MIT licensed; see [`LICENSE`](LICENSE).

The `r6 encyclopedia/` reference CSVs come from the Rainbow Six Siege Encyclopedia dataset,
licensed CC BY-SA 4.0, and attribution is required if you reuse them.

This is an independent project and is not affiliated with or endorsed by Ubisoft.
