# Siege Coach — Project Context for Claude

A natural-language analytics agent over Rainbow Six Siege match stats. The user asks a
plain-English question; the agent classifies it, runs a real query against local Postgres, and
returns real numbers from the data.

This is a portfolio/learning project with three explicit goals:
1. Build something functional and **measurable** — an actual eval score, not a demo
2. Learn RAG/retrieval and eval methodology hands-on
3. Produce a public GitHub project with a documented accuracy progression across versions

Package-specific guidance loads automatically when you work in `siege_coach_backend/`,
`siege_coach_frontend/`, `db/`, or `tests/`. Read those files rather than duplicating them here.

---

## How the user wants to work

- **Explain before doing.** Say what you're about to do and why, before you do it.
- **One thing at a time.** Don't batch changes into one response. Do a step, explain it, let the
  user understand it before moving on.
- **Learning-first.** The user wants to understand what's happening, not just have it done. If a
  concept is non-obvious, explain it briefly.
- **Keep `CHANGELOG.md` up to date.** After a scored eval run that closes out a version or phase,
  or a version bump, add a section with the score, what worked, what failed, and why. Entries
  must be self-contained. Ad hoc eval runs don't need an entry — see the `eval` skill.
- **Never work on master.** Branch before making changes, and `git fetch` first — local refs go
  stale.
- **Diagrams: Mermaid, not draw.io.** A prior draw.io attempt rendered unreadable and wasted
  significant tokens. Render-check Mermaid in `docs/` before committing —
  `npx @mermaid-js/mermaid-cli -p <puppeteer-config-with-installed-Chrome> -i <file> -o <tmp>`
  (the `-p` puppeteer config is required; mermaid-cli won't fetch Chrome in this environment).
  GitHub's renderer is also stricter than local previews (it chokes on `;` and `{}` inside
  sequence-diagram notes).
- **If a change alters something a doc describes, update that doc in the same commit** —
  `docs/architecture.md`, `docs/api-contract.md`, `docs/modules.md`, `docs/schema.md`. These were
  written from the code, not from summaries. Keep them that trustworthy.
- **Significant architecture decisions get an ADR** — the next number in `docs/adr/`, Nygard
  format (Context / Decision / Consequences, including the accepted downside), added to
  `docs/adr/README.md`'s index, in the same commit as the change. "Significant" means a new data
  system, a new external dependency pattern, a changed contract, or a reversal of an existing ADR
  (mark the old one Superseded). Routine features don't need one.
- **GitHub Issues is the backlog** (`milanmalhotra/Siege-Coach`):
  - Any new bug, enhancement, or task that comes up in conversation gets filed as an issue —
    don't leave follow-ups living only in chat logs or CHANGELOG flags.
  - Every issue gets a type label, a priority label, a parent epic, and a Project #1 add. Use the
    **`file-issue` skill**, which carries the `gh` syntax, severity mapping, and epic list.
  - Close an issue when its work ships, with a comment naming the version that resolved it.
  - Check open issues when picking what to work on next.
  - Issues span two sibling repos (`Siege-Coach` and `r6-rec-parser`). Before starting work on
    an issue, confirm which repo owns it; if it belongs to the other repo, say so and stop
    instead of investigating in the wrong tree.
- **Nothing Claude-process-related lives in the repo.** Design specs, implementation plans, and
  research notes go to the user's Obsidian vault, in `Specs/`, `Plans/`, `Research/`, or
  `Project Reviews/` — never a repo path. A repo full of AI-authored planning docs is noise to
  anyone reading the code, not portfolio signal.
  - **The vault connection's root already *is* "Siege Coach Brain."** Write to `Specs/...`
    directly — do NOT prefix paths with `Siege Coach Brain/` (e.g. `Siege Coach Brain/Specs/...`).
    That prefix names the vault, not a folder inside it, and has produced a redundant/incorrect
    path before. Run `mcp__obsidian__vault_list` with an empty path first if unsure what the root
    already contains.
- **Subagent-driven development is the default** for any brainstormed feature: a fresh implementer
  subagent per task, a task-scoped reviewer after each, and a whole-branch review before merge.
  Feature branches get a scoped exception to "never commit without asking."

---

## Current state

**`CHANGELOG.md` is the source of truth for what's shipped — read its top entry.** Don't trust a
version summary written into this file; one lived here and went five versions stale before it was
caught.

`siege-coach-plan.md` (gitignored) holds the full phase-by-phase narrative and research history.
Check its own status header for freshness.

---

## Architecture at a glance

Full detail in `docs/architecture.md`. The model worth holding in your head:

`answer()` in `siege_coach_backend/dispatch.py` runs
`classify_intent()` → an agent → narration for rows-type answers (skipped on the `evaluation`
stat_type). The chat UI's follow-up rewriting
(`resolve_followup()`) happens one layer up in `server.py`, before `answer()` is called; the CLI
is single-turn and skips it.

`classify_intent()` returns one of three intents — `historical` (RAG-retrieved schema chunks →
LLM-generated SQL → Postgres, with a retry loop), `live_player` (further dispatched on `stat_type`
to the Impact Score, coaching-signal, match-history, or live-API agent), or `out_of_scope` (a
fixed refusal, no further LLM call).

Everything that computes a real value is deterministic Python or a SQL view. The LLM classifies,
selects rows, and phrases prose — it never computes a score.

---

## Key decisions (don't relitigate without reason)

- **Postgres only** — no separate vector store; schema-chunk embeddings live in the same database as plain float arrays, ranked in-process (ADR-0017). The hosted proxy (`siege_coach_proxy/`, a separate deployable, ADR-0018) keeps its own SQLite for invite codes; that is not app data. The
  historical path retrieves schema chunks via RAG rather than stuffing the full schema into every
  prompt (that was the deliberately naive v1 baseline).
- **Eval-first** — the eval set exists before the agent runs, and every version ends with a score.
  Six suites: `eval/run_eval.py` (historical), `eval/run_live_smoke.py` (live, mostly frozen
  fixtures with real-API canaries behind `--live`), `eval/run_narration_eval.py` (narration prose
  scored against frozen inline rows, real LLM calls — v3.49, issue #121),
  `eval/run_retrieval_eval.py` (schema-chunk retrieval quality — pins question → must-include
  `chunk_id`(s), real Voyage embed calls, checked before SQL generation runs — issue #17),
  `eval/run_router_eval.py` (intent classification — pins question → expected `intent` and
  `stat_type`, real `classify_intent()` calls, the only suite covering `out_of_scope` beyond two
  trivial cases — issue #294), and `eval/run_api_eval.py` (FastAPI endpoints, fully mocked). The
  first five are per-version; the API eval is on-demand — it runs only when `server.py` or
  `eval/api_cases.json` changes (issue #159). The **`eval` skill** has the run procedure and the reporting convention.
- **`ask_model()` is the only door to the LLM.** No direct Anthropic SDK calls anywhere else.
- **The LLM phrases; it never computes.** Re-confirmed every time a new live-data feature gets
  brainstormed: SQL views beat open-ended LLM SQL.
- **Load 1 ranked CSV by default** — the full 20 GB is available but not needed for dev or eval.

`docs/adr/` records these and the rest with full rationale.

---

## Environment

- **Run Python via `venv/Scripts/python`** — the system python is a broken 3.8. `pyproject.toml`
  requires 3.14+ (the r6-rec-parser editable dependency needs stdlib `compression.zstd`).
- `.env` needs `DATABASE_URL`, `AGENT_DATABASE_URL`, `ANTHROPIC_API_KEY`, `VOYAGE_API_KEY`,
  `R6DATA_API_KEY`, and `R6_REPLAY_DIR` — see `.env.example`.

---

## Where things live

| | |
|---|---|
| `siege_coach_backend/` | FastAPI + CLI backend (the installable package) |
| `siege_coach_frontend/` | React + Vite chat UI |
| `db/` | `schema.sql` plus the CSV and API loaders |
| `eval/` | all six eval suites — cases, fixtures, runners, results |
| `tests/` | pytest, spanning backend + db + eval + scripts |
| `scripts/` | one-time utilities and dev-server launchers |
| `docs/` | architecture, api-contract, modules, schema, and ADRs |
| `r6 encyclopedia/` | small reference CSVs (Kaggle, CC BY-SA 4.0 — attribution required) |

Per-module responsibilities: `docs/modules.md`.
