---
name: backend-frontend-review
description: Use when running a staff-engineer-style code review of the Siege Coach backend and frontend — fans out the backend-reviewer and frontend-reviewer subagents in parallel and combines their findings into one Obsidian note.
---

# Backend + Frontend Review

## Overview

Runs a codebase review of Siege Coach's backend and frontend by launching 2 saved, report-only
subagents in parallel and combining their findings into one note. No code is ever changed by this
skill — it only reads, runs read-only verification commands (pytest, eval suites, vitest), and
writes one new note. Deliberately scoped to just these 2 agents (not all 4 reviewer types) to
keep any one run's token spend bounded — see `repo-hygiene-review` and `domain-eval-review` for
the other two, run separately.

## Procedure

0. **Preflight — Obsidian MCP.** Call `mcp__obsidian__vault_list` on the vault root before any
   other work. If the tool is absent from this session's registry or the call fails, hard stop:
   tell the user Obsidian is not running (or its MCP server is not connected) and ask them to
   start Obsidian and restart this session — the MCP tool registry is built at session start, so
   an Obsidian launched mid-session stays invisible. Do not launch the reviewers first and
   discover the dead connection at save time, and do not fall back to writing the note anywhere
   else.

1. **Launch both agents in parallel, in a single message with 2 `Agent` tool calls:**
   - `subagent_type: "backend-reviewer"`, prompt: "Run your full review of the Siege Coach
     backend and report your findings."
   - `subagent_type: "frontend-reviewer"`, prompt: "Run your full review of the Siege Coach
     frontend and report your findings."

2. **Collect results.** If one agent errors out or returns something that doesn't contain a
   `## Findings` section, do not fail the whole run — proceed with the other one, and note in the
   combined report exactly which section is missing and why (e.g. "Frontend review did not
   complete: <error>").

3. **Combine into one markdown document** with this structure:
   - Title: `# Backend + Frontend Review — <today's date>`
   - An **Overview** section: one short paragraph, plus a table of every `Critical` and `High`
     severity finding across both agents (columns: Agent, Severity, Category, Location, Summary),
     sorted Critical first. When two findings tie on severity, order them Backend before Frontend;
     within one agent's own findings, preserve the order they appear in that agent's `## Findings`
     section (do not re-sort within an agent). This is the "read this part first" section.
   - One section per agent, in this order: `## Backend`, `## Frontend` — each containing that
     agent's full response verbatim (its phase-by-phase `## Findings` breakdown and
     `### Overall assessment`), with every heading demoted by exactly one level so it nests under
     the agent's section instead of colliding with the note's own top-level headings: the agent's
     `## Findings` becomes `### Findings`, each `### Phase N: ...` subheading becomes `#### Phase
     N: ...`, and the closing `### Overall assessment` becomes `#### Overall assessment`. Demote
     every nested heading, not just the outermost one — a fresh agent should never leave phase
     subheadings at the same depth as the demoted `### Findings` wrapper. If one agent's section
     didn't complete (see step 2), still emit its `## Backend` or `## Frontend` heading — just put
     the "did not complete: <error>" note under it instead of a demoted `## Findings` block.
   - A closing line reminding the reader this is report-only: no fixes were applied and no
     GitHub issues were filed automatically — triage findings into issues manually.

4. **Save the note.** Use `mcp__obsidian__vault_write` to write the combined document to path
   `Project Reviews/YYYY-MM-DD-backend-frontend-review.md` (today's date) in the vault. If the
   write fails because the `Project Reviews/` folder doesn't exist yet, create the folder
   explicitly first via whatever Obsidian vault tool supports folder creation, then write again.

5. **Report back to the user**: confirm the note was saved (give the path), and briefly state how
   many Critical/High findings were surfaced across both agents, so they know whether to read it
   right away or at their leisure.

## Common mistakes

- Running the 2 agents sequentially instead of in one parallel message — defeats the point of
  fanning out and makes the review take 2x as long.
- Treating one agent's failure as a reason to abort the whole run — the other result is still
  valuable; note the gap and continue.
- Filing GitHub issues or editing code based on findings — this skill is report-only by design;
  that decision belongs to the user.
- Forgetting to demote each agent's internal headings by one level when assembling the combined
  note — their raw `## Findings` would otherwise collide with the combined document's own
  top-level section headings. This applies to every nested heading, not just the outermost one:
  `## Findings` → `### Findings`, `### Phase N: ...` → `#### Phase N: ...`, and
  `### Overall assessment` → `#### Overall assessment` all need to move down one level together.
- Also launching `repo-hygiene-reviewer` or `domain-eval-reviewer` here — those are separate
  skills (`repo-hygiene-review`, `domain-eval-review`) precisely so this one stays 2 agents, not 4.
