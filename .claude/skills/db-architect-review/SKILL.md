---
name: db-architect-review
description: Use when running a database architecture audit of Siege Coach — launches the db-architect-reviewer subagent (schema design, live data profiling, and usage analysis) and saves its findings plus draft schema-change SQL to an Obsidian note.
---

# DB Architect Review

## Overview

Runs a full database-architecture audit of the Siege Coach Postgres schema by launching one
saved, report-only subagent — schema design read, live-data profiling under a strictly
read-only transaction, and how the application actually uses each table — and saving its
findings plus any proposed schema-change SQL as a note. No schema, data, or code is ever changed
by this skill. Deliberately its own skill (not bundled into a full backend/frontend code review)
so it can be run on its own without also spending tokens on unrelated review scope.

## Procedure

0. **Preflight — Obsidian MCP.** Call `mcp__obsidian__vault_list` on the vault root before any
   other work. If the tool is absent from this session's registry or the call fails, hard stop:
   tell the user Obsidian is not running (or its MCP server is not connected) and ask them to
   start Obsidian and restart this session — the MCP tool registry is built at session start, so
   an Obsidian launched mid-session stays invisible. Do not launch the reviewer first and
   discover the dead connection at save time, and do not fall back to writing the note anywhere
   else.

1. **Launch the agent:** `subagent_type: "db-architect-reviewer"`, prompt: "Run your full
   database architecture audit and report your findings."

2. **Handle failure.** If the agent errors out or its response doesn't contain a `## Findings`
   section, do not save a note — report the failure directly to the user instead (there is
   nothing else to combine it with, unlike the 2-agent skill).

3. **Format as one markdown document:**
   - Title: `# Database Architecture Review — <today's date>`
   - The agent's full response verbatim (its phase-by-phase `## Findings` breakdown, its
     `## Proposed schema changes` section, and its closing `### Overall assessment`), with every
     heading demoted by exactly one level so it nests under the note's own top-level title
     instead of colliding with it: the agent's `## Findings` becomes `### Findings`, each
     `### Phase N: ...` subheading becomes `#### Phase N: ...`, `## Proposed schema changes`
     becomes `### Proposed schema changes`, and the closing `### Overall assessment` becomes
     `#### Overall assessment`. Demote every nested heading, not just the outermost one — a
     fresh agent should never leave phase subheadings at the same depth as the demoted
     `### Findings` wrapper.
   - A closing line reminding the reader this is report-only: no schema changes were applied,
     `db/schema.sql` was not touched, and the proposed SQL is a draft to review before
     hand-appending it yourself (this project has no migration framework — `schema.sql` is the
     only source of truth and changes are applied by re-running it in full) — and that no GitHub
     issues were filed automatically.

4. **Save the note.** Use `mcp__obsidian__vault_write` to write the document to path
   `Project Reviews/YYYY-MM-DD-db-architect-review.md` (today's date) in the vault. If the write
   fails because the `Project Reviews/` folder doesn't exist yet, create the folder explicitly
   first via whatever Obsidian vault tool supports folder creation, then write again.

5. **Report back to the user**: confirm the note was saved (give the path), and briefly state how
   many Critical/High findings were surfaced, so they know whether to read it right away or at
   their leisure.

## Common mistakes

- Also launching other reviewers (`repo-hygiene-reviewer`, `backend-reviewer`,
  `frontend-reviewer`, `domain-eval-reviewer`, `viz-coverage-reviewer`) here — this skill is
  deliberately single-agent; use the other review skills for those.
- Applying the proposed SQL yourself, or editing `db/schema.sql` based on the findings — this
  skill is report-only by design; applying changes is the user's call, made after reading the
  note.
- Letting the subagent run anything against the live database except `SELECT`/`EXPLAIN` inside a
  read-only transaction that gets rolled back, never committed — never allow it to reach for
  `INSERT`/`UPDATE`/`DELETE`/`ALTER`/`DROP`/`TRUNCATE`/`CREATE` under any circumstance.
- Filing GitHub issues automatically based on findings — this skill never does that; triage into
  issues is a manual follow-up.
- Forgetting to demote each of the agent's internal headings by one level when assembling the
  note — its raw `## Findings` would otherwise collide with the note's own top-level title. This
  applies to every nested heading, not just the outermost one: `## Findings` → `### Findings`,
  `### Phase N: ...` → `#### Phase N: ...`, `## Proposed schema changes` →
  `### Proposed schema changes`, and `### Overall assessment` → `#### Overall assessment` all
  need to move down one level together.
