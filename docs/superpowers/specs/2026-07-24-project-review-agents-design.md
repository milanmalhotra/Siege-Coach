# Project Review Agents — Staff-Engineer-Style Codebase Audit

**Status:** Approved, not yet implemented

**Context:** This project has been developed over many versions (v3.1 through v3.33) primarily
via subagent-driven-development, with CHANGELOG.md tracking eval scores but no standing mechanism
that steps back and reviews the codebase holistically — architecture, code quality, test
coverage, and (since this is a portfolio project interviewers will view) the GitHub repo's own
hygiene. Separately, r6-rec-parser's positions/yaw data becoming accurate (2026-07-22) unblocked
several replay-analysis features, but that's a different track — this spec is purely about
building the *review tooling itself*, not about reviewing any specific feature.

The user wants a repeatable, saved review capability: a set of reusable subagent definitions
(`.claude/agents/*.md`) they can invoke individually via the `Agent` tool, plus one combined
skill/command that fans all of them out together and synthesizes one report. This is meta-tooling
for the project, not a feature of the Siege Coach agent/product itself.

## In scope for this pass

- Four new saved subagent definitions under `.claude/agents/`:
  1. **`backend-reviewer`** — Fable model. Persona: principal/staff backend engineer. Scope:
     `siege_coach_backend/`, `db/`, `tests/` (excluding frontend/vitest tests). Reviews
     architecture adherence to this project's own documented decisions (CLAUDE.md's "Key
     decisions already made" section — deterministic-vs-LLM boundaries, the `ask_model()`
     single-door rule, the "never raise" contract on every live-data function), SQL/schema
     design, error handling, dead code, test coverage. Actually **runs** pytest and both eval
     suites (`eval/run_eval.py`, `eval/run_live_smoke.py`) to verify current pass rates rather
     than trusting CHANGELOG.md's claimed numbers.
  2. **`frontend-reviewer`** — Fable model. Persona: principal/staff frontend engineer. Scope:
     `siege_coach_frontend/`. Component structure, state management, accessibility, vitest
     coverage, design consistency, dead code. Runs the vitest suite to verify claimed coverage.
  3. **`repo-hygiene-reviewer`** — Sonnet model. Persona: principal/staff engineer doing a
     pre-interview repo audit. Scope: full git history (not just working tree) via `git log`/
     `git show`, `.gitignore` correctness, secret scanning, oversized/binary files, README/
     LICENSE/attribution completeness. Must distinguish "shows my engineering process" (keep —
     CLAUDE.md already calls out CHANGELOG.md and design specs as portfolio-relevant) from
     "internal working scaffolding not meant for outside eyes" (flag) — not a blanket "remove
     everything Claude-related" rule.
  4. **`domain-eval-reviewer`** — Sonnet model. Persona: avid/subject-matter-expert Rainbow Six
     Siege player. Scope: researches (via WebSearch/WebFetch) what real R6S players actually ask
     when seeking coaching (r/Rainbow6, coaching sites), cross-references against
     `eval/cases.json` + `eval/live_cases.json`'s current coverage, flags gaps. Checks existing
     open GitHub issues first (issue #63 already tracks this exact gap) so it reports genuinely
     new findings rather than re-surfacing what's already tracked.
- All four agents:
  - Are **report-only** — no `Edit`/`Write` tool access, no fixes applied, no GitHub issues
    filed automatically. The user triages findings into issues themselves after reading the
    report.
  - Work through an **explicit ordered checklist of phases** specific to their domain (e.g.
    backend: architecture → error handling → SQL/schema → test verification → dead
    code/security) rather than one unstructured pass.
  - End with a **structured findings list** as their final text output — not free prose — using
    a consistent field set (severity, category, location, summary, why it matters,
    recommendation) grouped by phase, so the orchestrating skill can reliably parse and
    synthesize across all four.
- One new skill, `/project-review`, that:
  1. Launches all four agents as parallel `Agent` tool calls in a single message.
  2. Collects each one's structured findings (if one agent fails, the other three still
     complete — the synthesis notes the gap rather than silently dropping that section).
  3. Synthesizes all findings into one severity-ranked note, grouped by agent/domain.
  4. Saves that note to the Obsidian vault (`C:\Users\mnm04\Desktop\Siege Coach Brain`), under a
     new `Project Reviews/` folder, named `YYYY-MM-DD-project-review.md`.
  5. No agent call is used for synthesis — the orchestrating session (already holding all four
     results) writes the note directly, keeping the review to exactly 4 agent calls per run.

## Explicitly out of scope

- **Auto-filing GitHub issues from findings.** User will manually triage the report and decide
  what becomes an issue — deliberate choice to avoid one deep review dumping 20+ issues into the
  backlog at once.
- **Auto-applying fixes.** All four agents are report-only by design; this is a review tool, not
  a refactoring tool.
- **The `ReportFindings` tool.** It exists for the host UI's own built-in code-review flow, not
  for handing structured data back to an orchestrating skill — using it here would mean findings
  render in the host UI but don't reliably return as parseable text to the skill doing the
  synthesis. Agents instead emit their structured findings as plain final-message text.
- **A 5th synthesis agent / Workflow-tool orchestration.** Four parallel `Agent` calls plus the
  orchestrating session doing synthesis directly is sufficient; introducing the `Workflow` tool
  or an extra agent call adds cost without a clear benefit here, and the user didn't ask for
  workflow-scale orchestration.
- **Reviewing any specific feature or fixing any finding this pass surfaces.** This spec is the
  tooling; running it and acting on its output is separate, future work.

## Architecture

```
/project-review invoked
  -> parallel Agent tool calls (single message, 4 calls):
       backend-reviewer   (Fable, subagent_type: backend-reviewer)
       frontend-reviewer  (Fable, subagent_type: frontend-reviewer)
       repo-hygiene-reviewer (Sonnet, subagent_type: repo-hygiene-reviewer)
       domain-eval-reviewer  (Sonnet, subagent_type: domain-eval-reviewer)
  -> each agent works its own ordered phase checklist, ends with a structured
     findings list (severity, category, location, summary, why it matters, recommendation)
  -> orchestrating session collects all 4 results (missing/failed ones noted, not fatal)
  -> synthesizes into one severity-ranked, domain-grouped markdown note
  -> saved via mcp__obsidian__vault_write to
     "Project Reviews/YYYY-MM-DD-project-review.md" in the Siege Coach Brain vault
  -> user reads it, manually decides what becomes a GitHub issue
```

### Components

- **`.claude/agents/backend-reviewer.md`**, **`.claude/agents/frontend-reviewer.md`**,
  **`.claude/agents/repo-hygiene-reviewer.md`**, **`.claude/agents/domain-eval-reviewer.md`** —
  new subagent definitions. Frontmatter sets `model` (fable/fable/sonnet/sonnet respectively) and
  a restricted tool list (`Read`, `Grep`, `Glob`, plus `Bash` for the two that need to run
  suites/git history, plus `WebSearch`/`WebFetch` for the domain agent) — no `Edit`/`Write`.
  System prompt for each: persona, phase checklist, structured-output format spec.
- **A new skill** (path TBD during planning — likely `.claude/skills/project-review/SKILL.md` or
  similar, following this repo's existing skill conventions) — instructions for fanning out the 4
  agents in parallel, collecting results, and writing the synthesized Obsidian note. This is the
  `/project-review` entry point.
- **No changes to `siege_coach_backend/` or `siege_coach_frontend/`** — this is pure tooling
  living alongside the codebase, not a feature of the Siege Coach product itself.

## Error handling

- Every agent is report-only: no `Edit`/`Write` access, so there's no risk of a review run
  mutating the codebase.
- If one of the four agents errors or times out, the skill proceeds with the remaining results
  and the synthesized note explicitly states which section is missing and why, rather than
  silently omitting it or failing the whole run.
- No GitHub issues are filed and no destructive action is taken as a result of any finding — the
  loop always ends with a saved note for the user to read.

## Testing

- No unit tests apply (this is agent/skill tooling, not application code). Validation is a
  dogfood run: invoke `/project-review` once against the current repo state, confirm all 4
  agents produce non-generic, structured findings (not just restating CHANGELOG.md), and confirm
  the synthesized note lands correctly in the Obsidian vault's `Project Reviews/` folder.
- Confirm the failure path manually (e.g. temporarily point one agent at a bad tool config) to
  verify the synthesis still completes and correctly flags the missing section.

## Open items to verify during implementation

- Exact skill file location and naming convention — check this repo's existing skills (if any)
  under `.claude/skills/` before picking a path; none currently exist in this repo based on the
  file map in CLAUDE.md, so this may be the first.
- Whether `mcp__obsidian__vault_write` auto-creates intermediate folders (`Project Reviews/`) or
  whether the skill needs to check/create the folder explicitly first — confirm during
  implementation.
- Exact severity taxonomy (proposed: Critical/High/Medium/Low) and whether all 4 agents should
  share identical category tags or domain-specific ones — pin down when writing each agent's
  system prompt.
