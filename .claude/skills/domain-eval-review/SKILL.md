---
name: domain-eval-review
description: Use when reviewing Siege Coach's eval coverage against what real Rainbow Six Siege players actually ask — launches the domain-eval-reviewer subagent and saves its findings to an Obsidian note.
---

# Domain & Eval Coverage Review

## Overview

Runs an eval-coverage review of Siege Coach, from the perspective of an avid R6S player, by
launching one saved, report-only subagent (with web research access) and saving its findings as a
note. No code or eval files are ever changed by this skill. Deliberately its own skill (not bundled
with the other reviewers) since it does open-ended web research and can take a while on its own.

## Procedure

0. **Preflight — Obsidian MCP.** Call `mcp__obsidian__vault_list` on the vault root before any
   other work. If the tool is absent from this session's registry or the call fails, hard stop:
   tell the user Obsidian is not running (or its MCP server is not connected) and ask them to
   start Obsidian and restart this session — the MCP tool registry is built at session start, so
   an Obsidian launched mid-session stays invisible. Do not launch the reviewer first and
   discover the dead connection at save time, and do not fall back to writing the note anywhere
   else.

1. **Launch the agent:** `subagent_type: "domain-eval-reviewer"`, prompt: "Run your full
   eval-coverage review and report your findings."

2. **Handle failure.** If the agent errors out or its response doesn't contain a `## Findings`
   section, do not save a note — report the failure directly to the user instead.

3. **Format as one markdown document:**
   - Title: `# Domain & Eval Coverage Review — <today's date>`
   - The agent's full response verbatim, with every heading demoted by exactly one level so it
     nests under the note's own top-level title instead of colliding with it: `## Findings` →
     `### Findings`, each `### Phase N: ...` → `#### Phase N: ...`, and `### Overall assessment`
     → `#### Overall assessment`. Demote every nested heading, not just the outermost one — a
     literal reading of "demoted by one level" applied only to the outer `## Findings` wrapper
     would leave the phase subheadings at the same depth as `### Findings` instead of nested
     under it.
   - A closing line reminding the reader this is report-only: no fixes were applied and no
     GitHub issues were filed automatically — triage findings into issues manually.

4. **Save the note.** Use `mcp__obsidian__vault_write` to write the document to path
   `Project Reviews/YYYY-MM-DD-domain-eval-review.md` (today's date) in the vault. If the write
   fails because the `Project Reviews/` folder doesn't exist yet, create the folder explicitly
   first via whatever Obsidian vault tool supports folder creation, then write again.

5. **Report back to the user**: confirm the note was saved (give the path), and briefly state how
   many Critical/High findings were surfaced, so they know whether to read it right away or at
   their leisure.

## Common mistakes

- Demoting only the outermost `## Findings` heading and leaving nested `### Phase N: ...`/
  `### Overall assessment` headings at their original level — every nested heading must drop by
  the same one level, not just the wrapper.
- Also launching `backend-reviewer`/`frontend-reviewer`/`repo-hygiene-reviewer` here — this skill
  is deliberately single-agent; use the other two skills for those.
- Filing GitHub issues or editing `eval/cases.json`/`eval/live_cases.json` based on findings —
  this skill is report-only by design; that decision belongs to the user.
- Treating issue #63 (or whatever the agent finds already tracked) as a new finding — the agent is
  instructed to check existing issues first; the skill itself doesn't need to re-check this, just
  pass the agent's output through.
