# Siege Coach — Build Plan

> **Status (as of v3.31, merged to master):** Phases 0–3 complete. All of Phase 3.5's originally
> entangled sub-items are now resolved: 3.5.1 (eval expansion), 3.5.2 (live-data retrieval —
> resolved as deterministic SQL, not vector embeddings), 3.5.3a (personal local chat UI, shipped
> as a web app, not an installed app), 3.5.4 (Impact Score), and 3.5.5 (match replay ingestion,
> shipped as a CLI-triggered sync, not a folder-watching installed app) are all DONE and merged.
> The router bug flagged in the old status note below was fixed and shipped in v3.12, alongside
> a second, independently-found flakiness fix — see CHANGELOG.md v3.12.
>
> **Since v3.11, also shipped:** v3.12 (router/eval fixes), v3.13 (a follow-up replay-ingestion
> fix), v3.14 (replay-derived coaching signals, closing 3.5.2), v3.15 (chat UI, closing 3.5.3a),
> v3.16 (rows narration — turned raw JSON row-dumps into coach-voice prose, surfacing two new
> routing bugs in the process), v3.17 (season history playlist split, fixing one of those two),
> v3.18 (match history routing, fixing the other and closing out both v3.16 follow-ups).
> Full detail for all of these lives in CHANGELOG.md, not duplicated here.
>
> **Also done, not yet implemented:** a Figma mockup pass for the next UI iteration (welcome
> screen, split chat + visualization panel, dark/light themes) — approved design, no code yet.
> Spec: `docs/superpowers/specs/2026-07-04-frontend-mockups-design.md`.
>
> **Superseded:** `hybrid-replay-ingestion` — addressed the r6data replay-upload endpoint's
> ~50-upload lifetime quota (a hard ceiling on how much match-history data can ever exist) via
> a local, quota-free parser (`r6-dissect`, patched) alongside continued r6data uploads while
> quota lasts. Real spike done against 30 real match folders. Superseded by the r6-rec-parser
> approach, which removes the upload quota entirely rather than working around it — see v3.31 in
> CHANGELOG.md. Spec: `docs/superpowers/specs/2026-07-04-hybrid-replay-ingestion-design.md`
> (status: Superseded).
>
> **Not yet started:** Phase 3.5.3b (public portfolio demo — multi-tenant, needs a hard
> server-side API budget cap, not yet brainstormed), new eval cases exercising `season_history`
> playlists and `match_history` (flagged as natural follow-ups in v3.17/v3.18, not blocking),
> better backend request logging in `agent/server.py` (currently none), and Phase 4 (the
> writeup).
>
> See the annotations below for what changed vs. this original plan and why.

A natural-language analytics agent over Rainbow Six Siege stats. Ask it a question in plain English; it figures out the query, runs it against a real database, and answers with the actual numbers.

**Why this project:** it closes the two gaps your resume doesn't show (RAG/retrieval and eval/measurement) while sitting directly on top of your existing strengths (Postgres, Trino, cross-DB querying, AI agents). The failures are objective — a query either returns the right rows or it doesn't — so the eval story writes itself. And it's a game you actually play, which is what gets a side project *finished*.

**The one rule that governs everything:** eval is the centerpiece, not an afterthought. Every version ends with a measured accuracy number. The story you're building toward is "v1 scored X%, I added retrieval, v2 scored Y%" — and that sentence is only true if you measure from day one.

---

## The North Star

By the end you have, in public, on your GitHub, with a writeup:

- ~~A working text-to-SQL agent over a real relational R6 dataset~~ ✅
- ~~A RAG layer that grounds the agent in the actual schema and game entities~~ ✅
- ~~A validation/retry loop that makes it reliable, not just demo-able~~ ✅
- ~~A reproducible eval harness with a documented accuracy progression across versions~~ ✅ (historical eval done at 39 cases; a separate live-data eval harness is the one open item)
- ~~A live data integration as the final flourish~~ ✅ core wiring done, one polish item (live eval harness) left

That package — especially the eval progression — reads as senior-level engineering, not prompt tinkering. That's the thing that gets you into a more AI-native company.

---

## Tech stack (all on your home turf)

- **Language:** Python. Even though you're a Java/TS shop, Python is the lingua franca of the AI ecosystem and worth the small ramp — it's also a resume signal in itself. (You *could* do this in TS; the Anthropic SDK is first-class there too. Pick Python unless you have a strong reason not to.)
- **Database:** Postgres. Already your strength. Add the `pgvector` extension in v2 for embeddings.
- **Model:** Claude via the Anthropic API. You already know the SDK from work.
- **Eval:** start hand-rolled (a JSON file of cases + a runner script). Add a framework only if you outgrow it.
- **Build tool:** Claude Code for scaffolding — you've got it installed.

A note on the model layer: keep the LLM calls behind a thin wrapper of your own from day one (one function, `ask_model(prompt) -> response`). It costs nothing now and means swapping models or adding caching later is a one-file change, not a refactor.

---

## ~~Phase 0 — Foundation (before any AI)~~ ✅ DONE

Goal: a loaded, queryable database and a repo skeleton. No agent yet. Resist the urge to skip ahead — a clean data foundation is what makes everything after it measurable.

### 0.1 — Get the data

Two datasets, two different jobs (this combination is what makes the schema relational and the project interesting):

1. **Encyclopedia dataset** (Kaggle: "Rainbow Six Siege Encyclopedia") — fresh, structural. Operators, weapons, maps, seasons, ranks. This is your "what exists in the game" reference layer. CC BY-SA 4.0 — **verify the license and attribute it** in your README.
2. **S5 Ranked dump** (Kaggle: "Rainbow Six Siege - S5 - Ranked Dataset", `dataDump_S5.csv`) — historical performance. Rounds played, win conditions, operator/map outcomes. This is your "how people actually perform" layer. It's old (Season 5); **label it as historical** in your writeup — for building and measuring the agent, the age is irrelevant.

> Both require a free Kaggle account. Download, then **eyeball the actual columns before trusting any schema below** — API-derived datasets drift, and snippet-level info is not ground truth.

### 0.2 — Repo skeleton

```
siege-coach/
  data/              # raw CSVs (gitignore the big ones)
  db/
    schema.sql       # table definitions
    load.py          # CSV -> Postgres loader
  agent/
    model.py         # thin LLM wrapper (ask_model)
    agent.py         # the core loop
    schema_context.py # how schema gets into the prompt
  eval/
    cases.json       # your eval set (the most important file in the repo)
    run_eval.py      # the runner
    results/         # timestamped eval outputs
  README.md          # the writeup — start it NOW, not at the end
```

### 0.3 — Load into Postgres

Design a small relational schema from the two sources. Rough shape (confirm against real columns):

- `operators` (name, role, side, season, …)
- `weapons` (name, type, damage, fire_rate, operator refs, …)
- `maps` (name, location, playlist, …)
- `ranks` / `seasons` (lookup tables)
- `round_performance` (operator_id FK, map_id FK, skill_rank, gamemode, wins, kills, deaths, time_played, …)

The FKs are the point. They force the agent to do joins, which is what separates this from a toy single-table lookup.

~~**Phase 0 done when:** you can open `psql` and hand-write a join query like "win rate by operator on each map for the top skill rank" and get sensible rows back. If *you* can't write that query, the agent can't either — so prove the data supports it first.~~

**Done.** Schema loaded (7 tables), verified with hand-written joins.

---

## ~~Phase 1 — v1: The naive agent + first eval~~ ✅ DONE

Goal: end-to-end working text-to-SQL with schema stuffed in the prompt, and a measured baseline accuracy. Intentionally simple. The point is to get a number.

### 1.1 — The agent loop

The simplest thing that works:

1. Take the user's natural-language question.
2. Build a prompt: the full schema (table defs + column descriptions) + the question + instruction to output a single SQL query.
3. Send to Claude, get SQL back.
4. Run the SQL against Postgres.
5. Return the rows (and optionally have Claude phrase a one-line answer).

No retrieval, no retry yet. Just the straight path.

### 1.2 — The eval set (do this *with* 1.1, not after)

Hand-write **20 questions** with known-correct answers. Spread them across difficulty:

- **Easy (single table):** "How many operators are attackers?"
- **Medium (one join):** "Which operator has the most kills on Clubhouse?"
- **Hard (multi-join + aggregation):** "What's the win rate by operator role on Bank at the highest skill rank?"
- **Adversarial (ambiguous / tricky phrasing):** "Who's the best defender?" (forces the agent to decide what "best" means — a great failure-surfacing case)

For each case store: the question, the expected answer (or expected rows / a checkable property), and a difficulty tag.

### 1.3 — The runner

`run_eval.py` loops the 20 cases, runs the agent on each, compares to expected, prints a score and a per-case pass/fail table, and **saves a timestamped result file**. The saved history is what lets you prove improvement later — don't skip the persistence.

~~**Phase 1 done when:** you can run one command and see "v1: 13/20 (65%)" plus which specific cases failed. That number is your baseline. Write it in the README.~~

**Done.** Actual v1 baseline: **3/5 (60%)** on the initial 5-case set (grew to 20 cases before v1 closed out — see CHANGELOG.md). Both v1 failures were output-formatting issues (extra columns, raw floats instead of rounded percentages), not wrong data — this shaped the eval comparator rewrite in v2.1.

---

## ~~Phase 2 — v2: RAG for schema grounding~~ ✅ DONE

Goal: replace "stuff the whole schema in the prompt" with "retrieve the relevant schema and game entities." Measure whether it helped. This is your RAG learning, and the heart of the differentiator.

### Why this matters

Two real reasons, both worth stating in your writeup:
1. **Scale:** Siege has dozens of operators, maps, and weapons. Dumping everything into every prompt is wasteful and gets worse as the schema grows. Retrieval scales; prompt-stuffing doesn't.
2. **Grounding:** when a user says "Ash," the agent should *retrieve* Ash's operator row, her weapons, and her relevant performance context — not guess from memory and hallucinate a column name.

### 2.1 — Set up pgvector

Add the extension to your existing Postgres (keeps you on home turf — no new datastore). Create an embeddings table for retrievable chunks: table/column descriptions, operator definitions, a stat glossary ("KOST means…", "what counts as an entry frag").

### 2.2 — Build the retrieval step

Before generating SQL: embed the user's question, retrieve the top-K relevant chunks (relevant tables, columns, entity definitions), and inject *only those* into the prompt instead of the whole schema.

### 2.3 — Re-run the same eval

Same 20 cases, unchanged. Compare to your v1 baseline. The delta is your story. If it didn't improve, that's *also* a finding worth writing up honestly — maybe your schema's small enough that stuffing was fine, which teaches you when RAG is and isn't worth it. (Either outcome is a stronger interview answer than a vague "I added RAG.")

~~**Phase 2 done when:** you have a documented before/after — "v1 65% → v2 X%" — and you can explain *why* it moved (or didn't).~~

**Done.** v2 (pgvector + Voyage AI embeddings, 10 schema chunks, top-4 retrieval) scored the
same 3/5 (60%) as v1 — RAG shifted *which* cases passed rather than the total, confirming the
bottleneck was output format, not retrieval. v2.1 rewrote the eval comparator to check values
instead of exact key/column matches → 5/5 (100%), an honestly-labeled "smarter eval, not a
smarter agent" result. v2.2 expanded to 20 cases → **18/20 (90%)**, the first statistically
meaningful score. Full detail and the "honest assessment" writeups for each sub-version are in
CHANGELOG.md, not duplicated here.

---

## Phase 3 — v3: Reliability + live data (mostly ✅ DONE — see status below)

Goal: make it robust, then make it real-time. This is where it stops being a demo and becomes a system.

### ~~3.1 — Validation / retry loop~~ ✅ DONE

~~The single highest-value reliability feature. When generated SQL fails (syntax error, bad column, empty result where one's expected): catch the error, feed it back to the model with the original question, and let it self-correct. Cap retries (e.g. 2) so it can't loop forever. This is exactly the "production AI reliability" muscle your career thesis is built on — make it prominent in the writeup.~~

**Done in v3.1.** `answer()` retries up to 2 times on SQL execution errors, feeding the exact
Postgres error back to the model. Verified with mocked success/failure scenarios before ever
touching the real eval. Score moved 18/20 → 19/20, though honestly that specific delta was
model variance, not the retry loop — neither v2.2 failure was an execution error. The retry
loop is real, verified infrastructure waiting for a genuine SQL-error case to prove itself on.

### ~~3.2 — Grow the eval set~~ ✅ DONE

~~Fold in every failure case you discovered along the way. Push toward ~40 cases. A bigger, harder eval set that you still score well on is more impressive than a small easy one.~~

**Done in v3.2/v3.3.** Rounding + name/safename prompt fixes → **20/20 (100%)** on the original
set (v3.2). Then expanded 20 → 39 cases (v3.3), adding coverage for the weapons/seasons/ranks
tables, platform/gamemode filters, junction-table aggregation, `COUNT(DISTINCT ...)` patterns,
and a deliberate join-fanout trap. Found and fixed a real bug in `embed_schema.py`'s retrieval
chunk (`gamemode`/`platform` enum values were wrong) and 3 ambiguous eval-question phrasings
along the way. Score after v3.3: **38/39 (97%)** — one known, named bug remained
(`hostage_defender_winrate` confused the `role` and `winrole` columns). **Fixed in v3.8** by
adding an explicit warning to the `win_rate_calculation` schema chunk. Current score: **39/39
(100%)**.
The plan doc's "adversarial/ambiguous" case type (e.g. "who's the best defender?") was
explicitly skipped — there's no principled ground truth for "best" without per-player
longitudinal data, which didn't exist until this same phase's live-data work landed.

### ~~3.3 — Wire in live data (r6data API)~~ ✅ CORE DONE (v3.4–v3.6) — one self-imposed step still open

~~Now — and only now, on top of a system that already works and is measured — add the live R6 API so it can answer about *any* player on demand, not just the static dump. Add caching and rate-limit handling. The convenient bit: the Encyclopedia dataset already came from this same source, so the schema should line up.~~

~~> **Verify before relying on it:** check r6data's current signup and free-tier limits yourself. It's a v3 concern, so nothing blocks you until here. Avoid the Ubisoft-wrapper libraries that need a 2FA-disabled burner account — a clean key-based API is what you want on a public portfolio repo.~~

**Verified, and it's a good thing we did.** Signed up at r6data.com, got a key. The dashboard
said "2500" with no unit — assumed monthly. A live test call's `X-RateLimit-*` response
headers told the real story: **40/minute, 400/hour, 2500/day**, not 2500/month (~30x more
generous). Caught this mid-build and went back to redesign the budget guard around the
correct tiers before writing more code on top of a wrong premise. Also found "player not
found" isn't a clean 404 — it's an HTTP 500 with a string-encoded nested error buried in the
body — and confirmed even failed calls consume quota (checked via header decrement on a real
not-found test call), so the budget tracker accounts for failed attempts too, not just
successes. Chose r6data.com specifically because it's key-based (no Ubisoft-account-linking
required), per the original note above.

Architecture that emerged (not originally spec'd at this level of detail — the plan doc just
said "add caching and rate-limit handling"):
- `agent/live_client.py` — raw HTTP transport, the only door to r6data (mirrors `model.py`'s
  role for the Anthropic API)
- `agent/live_budget.py` — tracks usage against all three rate-limit tiers, refuses new calls
  at 95% of any tier's cap
- `agent/live_stats.py` — cache (`live_stats_cache` table, 24h TTL) → budget check → API call
  → cache write, with graceful fallback to stale cache on quota exhaustion or API downtime
- `agent/router.py` — classifies each question as historical (existing SQL path, unchanged)
  or live-player (new path), extracting username/platform/stat_type via `ask_model()`
- `agent.py`'s `shape_live_rows()` — a self-caught gap: the live path initially returned raw
  API rows unfiltered ("K/D on most played operator" returned all 76 operators). Added a
  selection-only LLM pass that must exactly match one of the original rows or falls back
  unshaped — never trusted to invent values.

Verified with a deliberate mix of mocked tests (covering every branch — cache hit/miss,
staleness, budget exhaustion with/without cache fallback, not-found, auth errors — at zero
API cost) and a handful of real calls (confirmed end-to-end against a real username,
`GreasyJam`). Real quota spent building all of this: **single digits**, against a 2500/day cap.

Kept both static datasets (encyclopedia + ranked dump) rather than replacing them with the
live API — the live endpoints (`accountInfo`/`stats`/`operatorStats`) are scoped to one named
player, not population-level aggregates, so they're additive to the historical dataset, not a
replacement for it.

~~**Phase 3 done when:** the agent self-corrects on bad queries, scores well on the bigger eval set, and can answer a live question about a real player.~~ **All three met.**

~~What's not yet done, added by us rather than the original plan: a separate structural
live-data eval harness...~~ **Done in v3.7.** `eval/live_cases.json` (5 cases) +
`eval/run_live_smoke.py` check field presence/type rather than exact values, since live player
stats change over time and can't have a fixed expected answer like the other 39 cases. Score:
**5/5 (100%)** after fixing one case-authoring mistake (assumed `rank` was a string; it's
actually the numeric tier ID). Full detail in CHANGELOG.md.

---

## Phase 3.5 — Expansion: broader evals, live-data retrieval, and a chat UI

Added after Phase 3 closed at 39/39 — three gaps identified before starting the writeup, each
independent enough to be designed and built separately rather than as one project. Order
matters here: evals first (cheap, and tells us what real gaps exist before building anything
new on top of them), then live-data retrieval (may change what the UI needs to display), then
the UI last (the most iterate-over-time piece of the three).

### ~~3.5.1 — Grow the eval set with anticipated real-user questions~~ ✅ DONE

~~The current 39 cases were written to exercise the schema (joins, aggregations, junction
tables). Not yet covered: the specific phrasings and question shapes real users are likely to
ask that haven't come up yet. To be scoped in its own brainstorm.~~

**Done in v3.9/v3.10.** Added 10 new historical cases (3 operator/map comparisons, 3 chained
multi-filter questions, 2 deliberately ambiguous questions, 2 out-of-scope questions) and 15
new live cases (2 player-vs-player comparisons, 3 phrasing-variety cases, 2 first-person
clarifying-question cases, 1 playtime case, 3 weakness/best-operator/main-recommendation cases,
2 ban-lookup cases, 2 season-history cases). Extended `router.py` to classify comparison
questions (extracting 1-2 usernames), out-of-scope questions, first-person intent, and added
new r6data endpoints (`ban_status`, `season_history`, derived `playtime`).

Historical eval went 45/49 → (first automated schema-guidance fix regressed 3 previously-passing
cases to 43/49) → a corrected, precisely-scoped fix → **49/49 (100%)**. Full false-start-and-fix
narrative in CHANGELOG.md v3.9.

**v3.10** then converted most of the live eval from real-API/structural-only to frozen-fixture
snapshots with exact-value checks (9 of 18 non-canary cases), keeping only 2 cases as real-API
canaries gated behind a `--live` flag, plus a `capture_live_fixtures.py` refresh script. Live
smoke: **18/18 (100%)** with zero API calls, **20/20 (100%)** with `--live`. Full detail in
CHANGELOG.md v3.10.

Both v3.9 and v3.10's code changes are staged in git but not committed — the user commits
everything themselves. Draft commit messages for a 2-commit split were prepared in
conversation (not saved to a file) — if picking this back up, check `git status`/`git diff
--cached` first to see current state rather than assuming it's still exactly as left.

### ~~3.5.2 — Vector retrieval over live-player data~~ ✅ DONE (v3.14), reframed

~~Today, `live_stats.py` always hits the r6data API (or its 24h cache) per question and shapes
the raw rows with an LLM selection pass (`shape_live_rows`). This is a different retrieval
problem from the existing schema-chunk RAG in `embed_schema.py`/`schema_context.py` — that
system embeds static table/column *descriptions*; this would need to handle live, per-player,
time-varying *data*. Whether/how to embed and retrieve this (vs. the current fetch-and-shape
approach) is to be designed in its own brainstorm.~~

**Resolved during brainstorm: the answer is "don't embed anything."** Reframed from a
"live-data retrieval architecture" question to "deterministic SQL aggregates + narrow LLM
explanation" — the same pattern the Impact Score (3.5.4) already uses. Vector embeddings/
fine-tuning were concluded to be the wrong tool for structured numeric replay data; a plain
`GROUP BY`/aggregate query answers "what's my shot accuracy trend" more reliably than a
similarity search ever would. Shipped as `get_coaching_signals(username)` in
`agent/replay_ingest.py`, wired additively into the existing evaluation explanation step.
Spec: `docs/superpowers/specs/2026-07-03-replay-coaching-signals-design.md`.

### 3.5.3 — Chat UI

**3.5.3a (personal local chat UI) — ✅ DONE (v3.15).** The web-vs-installed-app question below
was resolved in favor of **a personal local web app** — FastAPI backend (`agent/server.py`)
wrapping the existing `answer()` pipeline unchanged, React+Vite frontend (`frontend/`), no auth,
CORS locked to localhost. This works because replay ingestion (3.5.5, also resolved below)
turned out not to need a folder-watching installed app either — a simple CLI-triggered sync
function was enough. Spec: `docs/superpowers/specs/2026-07-03-chat-ui-design.md`.

**3.5.3b (public portfolio demo) — still deferred, not yet brainstormed.** Multi-tenant, needs a
hard server-side API budget cap (confirmed decision: your own API key + cap, not visitor-BYOK).
Would allow visitor `.rec` uploads via a browser file-picker — no installed app needed for that
either, correcting the original assumption below that public/replay access requires desktop
installation.

~~Originally scoped as "a web interface to converse with the agent instead of the CLI." **That
assumption is now in question** — see 3.5.5 below. If the project wants to ingest local `.rec`
replay files (which only exist on the user's own machine, in the game's install directory),
the application needs local filesystem access a pure web app doesn't have. The user is now
leaning toward Siege Coach's end goal being an **installed application**, not a website,
specifically so it can watch for and read local `.rec` files. This needs to be resolved before
3.5.3's own brainstorm happens — don't scope a web-only chat UI without first deciding whether
the whole application is installed-desktop vs. browser-based, since that changes the tech stack
choice (e.g. Electron/Tauri-style desktop app with a local Python backend, vs. a web frontend
that would need some separate lightweight local helper/agent for file access). Not yet
brainstormed at all beyond this flag.~~

### ~~3.5.4 — Player evaluation / "Impact Score"~~ ✅ DONE (v3.11)

~~Motivated by two reference documents the user supplied (a JSON snippet defining KOST/
"SiegeGG rating"/skill-tier benchmarks, and a full `R6S_Player_Evaluation_Knowledge_Base.md`
— a 100-point weighted rubric across 10 metrics with role-specific KPIs) for "what makes a good
player," to ground comparison/weakness/main-recommendation questions in an actual scoring
framework instead of leaving them subjective.~~

**Done.** Shipped as the "Siege Coach Impact Score" (explicitly not branded "SiegeGG rating" —
see the framing decision below, which got confirmed). Full detail, including the two-stage
bug-hunt (small-sample-size fix, then an Attacker/Defender fairness fix found by cross-checking
a real player's data against r6.tracker.network) and a CLI crash caught during final review, is
in CHANGELOG.md's v3.11 entry — not duplicated here. Design docs:
`docs/superpowers/specs/2026-07-03-player-evaluation-impact-score-design.md` and
`docs/superpowers/specs/2026-07-03-impact-score-side-aware-scoring-design.md`. The two open
decisions below (framing/naming, NL explanation layer) were both confirmed as originally
proposed. The research notes below are kept for reference (still accurate — nothing about the
underlying data-availability findings changed).

**Research done (via web search, not yet independently re-verified beyond that):**
- KOST is real, originates from siege.gg (modeled on CS:GO's KAST). The only benchmark number
  corroborated across independent sources: **~65% average KOST**. No sourced "70%+ = pro" tier
  found anywhere.
- "SiegeGG rating" is real but **era-relative** (1.0 = current pro-play average, not a fixed
  scale) and has been rebalanced at least once — a fixed "1.10-1.15 = good" tier table
  (as in the user's JSON doc) doesn't match how the real system works.
- "Role-adjusted K/D" and "Utility Efficiency" as named, formal, published metrics: **not
  found** — real underlying philosophy (support players shouldn't be judged on raw K/D), no
  documented formula anywhere.
- No CS:GO-HLTV-2.0-style industry-consensus single rating exists for Siege.
- Most specific tier percentages in both source documents are likely the author's own
  reasonable estimates, not sourced industry data.
- **Per-round event data for arbitrary players via a live/remote API: not obtainable.**
  Confirmed by researching how Tracker Network gets it: passive crowdsourced lobby capture via
  a live client-side overlay app (Overwolf GEP), not an API pull — it captures round events for
  everyone in a live match lobby while their app is running, which is why even non-users can
  show up in their data. The only real match/round API is GRID's official Ubisoft partnership
  (`grid.gg`), gated behind a business application aimed at pro teams/betting platforms — not
  self-serve.
- **Overwolf GEP's own event schema, checked field-by-field against the live official docs:**
  shot accuracy, duel-initiative timing, and bomb-plant attribution are **fundamentally
  absent** — no shot/miss event exists at all; `defuser_planted`/`defuser_disabled` carry a
  literal empty payload; and the one rich kill/death log that does exist (`kill_log`/
  `death_log`, with weapon/headshot/position) is **local-player-scoped only** — never covers a
  duel between two other players. GEP live-capture is a dead end for this use case even if we
  built a full desktop-overlay app.
- **`.rec` replay files, parsed via r6data's own API, are dramatically more capable than
  expected — this reverses the earlier conclusion.** Made one real test call: located actual
  local `.rec` files on this machine (`[Steam install]\Tom Clancy's Rainbow Six
  Siege\MatchReplay\Match-.../`), uploaded a real 3-round match to `r6data.com`'s replay
  endpoint, and inspected the genuine parsed response (saved at `_replay_response.json` in the
  repo root for reference). It contains, per round: `shots[]` (every shot fired — player,
  x/y/z, yaw/pitch, timestamp), `hits[]` (shooter, victim, shot/hit time, damage, headshot,
  resulting HP — **shot accuracy is directly computable** from shots-vs-hits), a `trades[]`
  field (trade detection, built in), `players[].frames[]` (continuous per-player position/
  stance/aim over the whole round, not just at death), plus `weapons`, `loadouts`,
  `operatorSwaps`, `equipmentSwitches`, `destructionEvents`, `reinforcements`, `deathTimings`,
  `scoreUpdates`, `bombSite`/`bombPlant`. This is far beyond what the open-source `r6-dissect`
  parser exposes (confirmed separately: its own roadmap lists "track bullet hits/misses" and
  "track movement packets" as **not yet implemented**) — r6data has built substantially past
  its own publicly documented schema. **Duel-initiative (who fired first) is now plausible**
  too, by comparing both players' `shots` timestamps in the window around a kill, though this
  hasn't been verified with an actual reconstruction yet.
- **The real constraint is access, not data richness.** Local `.rec` retention is tight (~12
  files kept before deletion, triggered by playing/watching more replays — not a generous
  time-based window), and r6data's replay *storage* quota is separately tier-gated from its
  regular API call budget (free tier: only 10 stored matches total). Any ingestion design needs
  to treat "capture it before it's gone" as a real constraint, and "don't blow the storage
  quota" as a second one.

**Design as shipped** (both open decisions below were confirmed as proposed):
- 6 metrics computable from `operator_stats`'s raw API fields, weighted to 100: Win Rate (38,
  `matchWinPercent`), Entry Success Rate (23, `firstBloods/(firstBloods+firstDeaths)`, Attacker
  rows only — see the side-aware fix in CHANGELOG.md v3.11), K/D (15, `kd`), Survival Rate (8,
  `(roundsPlayed-deaths)/roundsPlayed`), Clutch Rate (8, `clutches/(clutches+clutchesLost)`),
  Headshot % (8, `headshotPercent`). KOST, Trade Rate, Utility Efficiency, Objective Contribution
  explicitly excluded rather than faked.
- Role adjustment via the *existing* local `operators` table's `roles`/`side` columns — no new
  data source needed.
- `stat_type: "evaluation"` in `router.py`; fetch `operator_stats` → compute the 6 score
  components deterministically in code → cross-reference local `operators.roles` → a
  narrowly-scoped LLM explanation step turning the numbers into prose.
- Resolved the previously-punted "keep it structural/subjective" live-eval cases
  (`live_best_operator_greasyjam`, `live_weakness_greasyjam`, `live_main_recommendation_greasyjam`)
  with an actual principled, explained answer — now split into separate Attacker/Defender
  answers (v3.11's side-aware fix).
1. **Framing/naming:** confirmed — shipped as "Siege Coach Impact Score," not "SiegeGG rating."
2. **Natural-language explanation layer:** confirmed and built — the first prose-producing step
   in the codebase, narrowly scoped to evaluation-type questions only.

**Note (still relevant, not yet acted on):** this rubric predates the 3.5.5 replay-parser
discovery below. Once 3.5.5 is real, it could likely be substantially upgraded (real shot
accuracy instead of an excluded metric, real trade rate, possibly real duel-initiative) — this
tradeoff (revisit 3.5.4's rubric vs. leave it as a stable `operator_stats`-only baseline) should
be flagged explicitly whenever 3.5.5 is brainstormed.

### 3.5.5 — Match replay ingestion pipeline ✅ DONE (v3.5.5/v3.12), architecture simpler than proposed

**Shipped without needing an installed app.** The end-state below correctly identified the real
constraints (tight local `.rec` retention, r6data's separate 10-match free-tier storage quota)
but overshot on the mechanism: no folder-watching daemon was built. Instead,
`replay_ingest.sync_replays()` runs once at the start of every CLI launch (`main()` in
`agent/agent.py`), scans the configured replay directory, uploads any not-yet-ingested match,
and persists the parsed result to Postgres (`replay_matches`/`replay_operator_round_stats`/
`replay_engagements`) — permanently, surviving even after the local `.rec` file is deleted.
This is also why 3.5.3 above didn't need to become an installed app: a personal local web app
launched the same way (`uvicorn` + the existing CLI's sync call) covers the same ground.
Coaching-signal computation over this data was resolved separately, see 3.5.2 above.
**The free-tier 10-match storage quota was hit for real** (not hypothetical) during
match-history-routing (v3.18) — see the `hybrid-replay-ingestion` spec (referenced in the status
block up top) for the originally-proposed fix, later superseded by the r6-rec-parser approach
(v3.31), which removes the quota entirely rather than working around it. Spec:
`docs/superpowers/specs/2026-07-03-replay-ingestion-design.md`.

**Original idea, kept for the research record below (context for why the eventual design looks
the way it does):**

New idea from tonight's continued research (see 3.5.4's replay-parser findings above): since
r6data's replay parser gives genuinely rich per-shot/per-hit/per-position match data, and the
real constraint is that local `.rec` files disappear quickly (~12-file retention) and only
exist on the user's own machine, the proposed end-state architecture is:

- **Siege Coach becomes an installed application, not a web app** — specifically so it can
  access the local filesystem to find and watch the game's `MatchReplay` directory (confirmed
  location: inside the Steam/Ubisoft Connect install directory, not `Documents\My Games`).
- **Watch for new `.rec` files as they appear**, upload each completed match's round files to
  r6data's replay endpoint automatically (before the local retention cap deletes them),
  retrieve the parsed result, and **persist it to Postgres permanently** — so the data survives
  even after the local `.rec` file itself is gone. Vector-embedding some/all of this data was
  raised as a possibility (for retrieval speed/accuracy) but not yet evaluated against just
  storing it relationally — needs its own design discussion (this is exactly the kind of
  "live/per-match data retrieval" question already flagged back in 3.5.2, so these two brainstorm
  items likely need to happen together, not independently).
- **End goal stated by the user tonight:** accumulate enough of this real per-match data over
  time to eventually support genuine coaching suggestions — e.g. shot accuracy trends, win-rate
  in engagements where you see the enemy first vs. they see you first, per-operator/per-map
  patterns — grounded in real match telemetry rather than the aggregate lifetime stats
  `operator_stats` provides today.

**Explicitly not yet designed:** the DB schema for storing this (new tables? how much of the
~250KB-per-round raw response to keep vs. derive-and-discard?), the folder-watching mechanism,
matchID-from-file-content parsing (confirmed: matchID is NOT derivable from the filename, only
from parsing/uploading the file), replay storage quota management (rotate old matches out once
you approach the 10-match free-tier cap?), and — the biggest open one — **the installed-app
tech stack decision**, which also reopens 3.5.3 (chat UI) above. Ubisoft's ToS was checked
briefly and found ambiguous-not-clearly-prohibited for a passive local script that uploads to a
third party, but this deserves a closer look before committing to the design, not just the
one-paragraph check done tonight.

**Next steps when resuming:** this needs its own brainstorm (purpose/constraints/success
criteria, not just "the idea"), and it's tightly coupled enough to 3.5.2 (live-data retrieval)
and 3.5.3 (chat UI's tech-stack question) that doing all three as one combined brainstorm may
make more sense than three separate ones — worth deciding that explicitly before diving into
any one of them.

---

## Phase 4 — The writeup (the part that does the career work)

The code is the work; the writeup is what makes the work *legible* to someone deciding whether to hire you. Don't treat it as an afterthought — start the README in Phase 0 and grow it as you go.

Structure it as a story:
- The problem and why you built it
- Architecture (your schema diagram, the agent loop, the RAG layer)
- **The eval journey** — the accuracy progression across versions, with the specific changes that moved the number. This is the centerpiece. This is the thing almost no one else's side project has.
- What you'd do next

Then: ship it deployed if you reasonably can, and consider a short blog post or a Loom walkthrough. A discoverable, shareable artifact massively outperforms a private repo.

---

## Sequencing & guardrails

- **Don't drop the senior promotion.** It's real, fast leverage. Protect both; this project is complementary to it, not a substitute. Getting promoted *and* shipping this is a strictly stronger position than either alone.
- **Scope each version brutally.** A finished v1 beats an abandoned v3. Each phase is a clean stopping point that's already worth showing and already a resume bullet.
- **Keep applying in the background** regardless of where the project is — you interview better each cycle, and the project gives you something concrete to talk about even half-built.
- **Resume bullets, ready as you go:** "Built a text-to-SQL agent over a relational R6 dataset; improved accuracy from 65% to X% via schema-retrieval RAG" / "Added a self-correcting validation loop and live API integration with caching and rate-limit handling."

---

## ~~Your immediate next three steps~~ ✅ ALL DONE (Phase 0)

~~1. Create the Kaggle account and download both datasets. Open the CSVs and read the real columns.~~
~~2. Stand up the repo skeleton and a local Postgres; load the data; hand-write one join query to prove the data supports real questions.~~
~~3. Write your first 5 eval cases (you don't need all 20 to start) so eval exists before the agent does.~~

~~Everything else follows from those three.~~

### Actual next steps from here (as of v3.18)

Phase 3 and all of Phase 3.5's originally-entangled sub-items (3.5.1, 3.5.2, 3.5.3a, 3.5.4,
3.5.5) are closed and merged to master. The writeup is still deliberately on hold.

1. ~~Brainstorm and build 3.5.1 — broader eval coverage for anticipated real-user questions.~~ ✅ Done.
2. ~~Brainstorm and build 3.5.4 — player evaluation / Impact Score.~~ ✅ Done (v3.11).
3. ~~Fix the router bug misclassifying two-player comparison questions into the `"evaluation"`
   stat_type.~~ ✅ Done (v3.12).
4. ~~Decide sequencing for 3.5.2/3.5.3/3.5.5 and resume them.~~ ✅ Done — all three shipped
   (v3.14, v3.15, v3.5.5/v3.12), architecture turned out simpler than the entangled installed-app
   assumption originally implied (see each section above).
5. ~~Fix the two routing bugs rows narration (v3.16) surfaced.~~ ✅ Done — season playlist split
   (v3.17), match history routing (v3.18).
6. ~~Next decision point.~~ ✅ Resolved since this was written — frontend mockups shipped
   (chat UI v3.19, viz pipeline redesign v3.29), backend request logging shipped (v3.26), and
   `hybrid-replay-ingestion` was superseded rather than built (r6-rec-parser, v3.31, see status
   block up top). New eval cases for `season_history`/`match_history` and 3.5.3b (public demo) —
   check CHANGELOG.md for current status rather than trusting this line.
7. Then Phase 4 — the writeup.

---

## Open items to verify yourself (don't take search snippets as truth)

- ~~Exact columns and data quality of both Kaggle datasets (eyeball after download)~~ ✅ done, Phase 0
- ~~Encyclopedia dataset license terms — CC BY-SA 4.0 means attribute + share-alike; confirm and comply~~ ✅ done — attribution line confirmed present in README.md
- ~~r6data current signup flow and free-tier rate limits (only matters at Phase 3)~~ ✅ done —
  **actual limits: 40/minute, 400/hour, 2500/day** (confirmed from live `X-RateLimit-*`
  response headers, not the ambiguous "2500" the dashboard showed). "Player not found" comes
  back as an HTTP 500 with a nested string-encoded error, not a clean 404 — also confirmed
  live, not assumed.
