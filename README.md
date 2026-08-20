# Siege Coach

A natural-language analytics agent over Rainbow Six Siege match stats. Ask it a question in
plain English — about historical ranked data, a live player's current stats, or your own local
match replays — and it routes to the right data source, runs a real query, and answers with
actual numbers plus a short coach-voice explanation.

**Current status (v3.34):** historical eval 49/49 (100%), live-player smoke eval 33/33 (100%),
320/320 pytest, 83/83 vitest, 0 ESLint problems. See `CHANGELOG.md` for the full version-by-version
progression from the v1 baseline (3/5) to here.

**Data sources:**
- [Rainbow Six Siege Encyclopedia](https://www.kaggle.com/datasets/ektarr/rainbow-six-siege-encyclopedia) (CC BY-SA 4.0) — operators, weapons, maps, ranks, seasons
- [Rainbow Six Siege – S5 – Ranked Dataset](https://www.kaggle.com/datasets/maxcobra/rainbow-six-siege-s5-ranked-dataset) — Season 5 (2017) historical match data; labeled as historical throughout the app
- [r6data API](https://r6data.com) — live/current player stats (rank, operator stats, evaluation)
- Local `.rec` match replay files, parsed by a companion project ([r6-rec-parser](#local-replay-ingestion-optional)) — per-round shot/kill/engagement detail for your own matches

---

## Example

```
$ python -m siege_coach_backend.cli "Which operator had the most wins on Clubhouse?"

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
relevant chart (via ECharts) instead of a terminal transcript.

---

## Architecture

```
user question
  -> resolve_followup()   (rewrites conversational follow-ups into standalone questions)
  -> classify_intent()    -> one of three intents:

     "historical"    -> RAG-retrieved schema chunks (Voyage embeddings) -> Claude generates SQL
                         -> Postgres executes -> retry loop on failure

     "live_player"    -> stat_type dispatches to:
                         - evaluation     -> deterministic Impact Score + narrow LLM explanation
                         - match_history  -> 100% local Postgres (your ingested replays)
                         - anything else  -> r6data API + cache, LLM row selection

     "out_of_scope"   -> fixed refusal, no LLM call beyond classification

  -> narrate_rows()   additively attaches 1-3 sentences of coach-voice prose to any rows-type
                       answer (best-effort; never blocks the underlying answer if it fails)
  -> returned to the CLI or the chat UI
```

Every live-data function follows the same contract: never raise, fold every failure mode into
an empty result or an `{"error": ...}` dict.

**Tables:** `operators`, `weapons`, `operator_weapons`, `maps`, `ranks`, `seasons`,
`round_performance` (historical), `live_stats_cache`, `live_api_usage` (live player data),
`ingested_replays`, `replay_matches`, `replay_operator_round_stats`, `replay_engagements`
(local replay ingestion). Full schema: `db/schema.sql`.

**Deeper documentation** (Mermaid diagrams throughout):

- [`docs/architecture.md`](docs/architecture.md) — system context, the four data planes, the full request flow, and every LLM call site with its validation guard
- [`docs/api-contract.md`](docs/api-contract.md) — each endpoint and every answer-payload variant the frontend switches on
- [`docs/modules.md`](docs/modules.md) — backend layering diagram and per-module responsibilities
- [`docs/schema.md`](docs/schema.md) — database ER diagrams
- [`docs/proxy-deploy.md`](docs/proxy-deploy.md) — runbook for the hosted proxy on Fly.io (deploy, invite codes, key rotation)
- [`docs/adr/`](docs/adr/README.md) — architecture decision records for the ten decisions that shaped the codebase

---

## Tech stack

| Thing | Choice |
|-------|--------|
| Language | Python (backend), JS/React (frontend) |
| Database | PostgreSQL (schema-chunk embeddings stored as float arrays, ranked in-process) |
| LLM | Claude via the Anthropic API |
| Backend server | FastAPI (`siege_coach_backend/server.py`) |
| Frontend | React + Vite chat UI (`siege_coach_frontend/`) |
| Eval | Hand-rolled JSON cases + runner scripts (`eval/`) |
| Tests | pytest (backend), vitest (frontend pure-logic modules) |

---

## Install (testers)

Siege Coach ships as a Windows installer: a Tauri window around the full backend, with its own
embedded PostgreSQL, a bundled example dataset, and the hosted API proxy doing the vendor
calls (you need an invite code, not API keys). Download the latest `Siege Coach_*_x64-setup.exe`
from the GitHub Releases page, run it, and paste your invite code when asked. First launch
takes about a minute while the local database is prepared; after that it starts in seconds.
"Try it with example data" explores the app as GreasyJam without a gamertag or replay folder.

## Setup

**Prerequisites:** Python 3.11+, Node 18+, PostgreSQL with `psql` on PATH.

```bash
# 1. Install backend dependencies
pip install -r requirements.txt

# 2. Create the database and schema
createdb siege_coach
psql siege_coach < db/schema.sql

# 3. Configure environment
cp .env.example .env
# Edit .env: set DATABASE_URL, ANTHROPIC_API_KEY, VOYAGE_API_KEY, R6DATA_API_KEY
# (R6DATA_API_KEY and R6_REPLAY_DIR are only needed for the live-player and replay features)

# 4. Load data (encyclopedia + 1 ranked file to start; pass --all for the full 22-file dataset)
python db/load.py

# 5. Embed the schema chunks used for RAG retrieval (one-time)
python scripts/embed_schema.py

# 6. Run the agent on a question
python -m siege_coach_backend.cli "Which operator had the most wins on Clubhouse?"

# 7. Score the eval suites
python eval/run_eval.py           # historical eval (Season 5 + encyclopedia)
python eval/run_live_smoke.py     # live-player eval (frozen fixtures, no API calls)
```

### Running the chat UI

```bash
# Backend (from repo root)
uvicorn siege_coach_backend.server:app --reload --port 8000

# Frontend (from siege_coach_frontend/)
npm install
npm run dev
```

### Local replay ingestion (optional)

Parsing your own local `.rec` match replay files (for the `match_history` and coaching-signal
features) depends on a separate, private companion project, **r6-rec-parser**, referenced in
`requirements.txt` as an editable sibling install (`-e ../r6-rec-parser`). This is not required
for the historical or live-player features — if you don't have that project cloned alongside
this repo, comment out that line in `requirements.txt` before installing and skip step 4 above
for replay data; everything else works standalone.

---

## Eval progression

See `CHANGELOG.md` for the full version-by-version history. Highlights:

| Version | Approach | Score |
|---------|----------|-------|
| v1 | Full schema in prompt (baseline) | 3/5 (60%) |
| v2 | pgvector schema retrieval (RAG) | 3/5 (60%) |
| v2.2 | Expanded to 20 eval cases | 18/20 (90%) |
| v3+ | Self-correcting retry loop, live-player data, replay ingestion, chat UI | see below |
| v3.34 (current) | Historical 49/49, live smoke 33/33, 320 pytest, 83 vitest | 100% across the board |

---

## What I'd do next

- `season_history` playlist filtering and `match_history` don't yet have dedicated eval cases
  (flagged in `CHANGELOG.md` as a follow-up)
- Expand the frontend viz layer beyond the current chart set
- Publish `r6-rec-parser` (or vendor the parts Siege Coach needs) so the repo installs standalone
