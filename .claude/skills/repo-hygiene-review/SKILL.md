---
name: repo-hygiene-review
description: Use when running a pre-interview GitHub repo hygiene audit of Siege Coach — launches the repo-hygiene-reviewer subagent and saves its findings to an Obsidian note.
---

# Repo Hygiene Review

## Overview

Runs a full working-tree-and-git-history hygiene audit of the Siege Coach repo by launching one
saved, report-only subagent and saving its findings as a note. No code or history is ever changed
by this skill. Deliberately its own skill (not bundled with the backend/frontend review) so it can
be run on its own without also spending tokens on a full code review.

## Procedure

0. **Preflight — Obsidian MCP.** Call `mcp__obsidian__vault_list` on the vault root before any
   other work. If the tool is absent from this session's registry or the call fails, hard stop:
   tell the user Obsidian is not running (or its MCP server is not connected) and ask them to
   start Obsidian and restart this session — the MCP tool registry is built at session start, so
   an Obsidian launched mid-session stays invisible. Do not launch the reviewer first and
   discover the dead connection at save time, and do not fall back to writing the note anywhere
   else.

1. **Launch the agent:** `subagent_type: "repo-hygiene-reviewer"`, prompt: "Run your full repo
   hygiene audit and report your findings."

2. **Handle failure.** If the agent errors out or its response doesn't contain a `## Findings`
   section, do not save a note — report the failure directly to the user instead (there is
   nothing else to combine it with, unlike the 2-agent skill).

3. **Format as one markdown document:**
   - Title: `# Repo Hygiene Review — <today's date>`
   - The agent's full response verbatim (its phase-by-phase `## Findings` breakdown and
     `### Overall assessment`), with every heading demoted by exactly one level so it nests under
     the note's own top-level title instead of colliding with it: the agent's `## Findings`
     becomes `### Findings`, each `### Phase N: ...` subheading becomes `#### Phase N: ...`, and
     the closing `### Overall assessment` becomes `#### Overall assessment`. Demote every nested
     heading, not just the outermost one — a fresh agent should never leave phase subheadings at
     the same depth as the demoted `### Findings` wrapper.
   - A closing line reminding the reader this is report-only: no fixes were applied and no
     GitHub issues were filed automatically — triage findings into issues manually.

4. **Save the note.** Use `mcp__obsidian__vault_write` to write the document to path
   `Project Reviews/YYYY-MM-DD-repo-hygiene-review.md` (today's date) in the vault. If the write
   fails because the `Project Reviews/` folder doesn't exist yet, create the folder explicitly
   first via whatever Obsidian vault tool supports folder creation, then write again.

5. **Report back to the user**: confirm the note was saved (give the path), and briefly state how
   many Critical/High findings were surfaced, so they know whether to read it right away or at
   their leisure.

## Common mistakes

- Also launching `backend-reviewer`/`frontend-reviewer`/`domain-eval-reviewer` here — this skill
  is deliberately single-agent; use the other two skills for those.
- Filing GitHub issues or editing code/history based on findings — this skill is report-only by
  design; that decision belongs to the user.
- Forgetting to demote each of the agent's internal headings by one level when assembling the
  note — its raw `## Findings` would otherwise collide with the note's own top-level title. This
  applies to every nested heading, not just the outermost one: `## Findings` → `### Findings`,
  `### Phase N: ...` → `#### Phase N: ...`, and `### Overall assessment` →
  `#### Overall assessment` all need to move down one level together.
