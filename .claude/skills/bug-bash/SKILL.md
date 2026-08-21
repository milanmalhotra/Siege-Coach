---
name: bug-bash
description: Use when hunting for bugs in the live Siege Coach app by actually using it, or when the concern is that answers, data or visualizations are wrong, misleading, or unhelpful rather than broken, including cases where the app works exactly as designed and the design is the problem. Covers multi-turn conversations, context chaining, chat history, all three intents, and visualization correctness.
---

# Bug Bash

## Overview

Runs an open-ended, browser-driven bug hunt against the **running** Siege Coach app — the one path
neither the eval suites (curated single-question correctness) nor the static reviewer subagents
(read code, never run the app) cover: multi-turn conversations, context chaining across turns, chat
history persistence, and real UI behavior.

Launches one saved subagent (`bug-bash-tester`) that
freely explores the live app, then — unlike the report-only review skills, but like
`viz-coverage-review` — files a new GitHub epic + prioritized sub-issues for confirmed findings,
only after showing you the findings and getting explicit confirmation first. This is a discovery
tool, not a regression gate: findings are novel bugs surfaced by open-ended exploration, not
re-runs of a fixed script.

The tester judges for itself whether the content, data and visuals are correct for the question
asked, and treats "the app is behaving as designed" as a diagnosis rather than a defense. A design
that produces a wrong or misleading answer is a wrong design, and this is the only review in the
project positioned to catch that, since a static reviewer reading the same code concludes it works.
Expect a meaningful share of findings to be design-level rather than defects, and expect to spend
real effort verifying them before anything reaches GitHub.

## Procedure

### Phase 0: Preflight — Obsidian MCP

0. **Verify the Obsidian MCP connection before any other work.** Call
   `mcp__obsidian__vault_list` on the vault root. If the tool is absent from this session's
   registry or the call fails, hard stop: tell the user Obsidian is not running (or its MCP
   server is not connected) and ask them to start Obsidian and restart this session — the MCP
   tool registry is built at session start, so an Obsidian launched mid-session stays invisible.
   Do not run the bug hunt first and discover the dead connection at save time, and do not fall
   back to writing the note anywhere else.

### Phase 1: Verify the app is actually testable

1. **Connect to Chrome.** Load the `claude-in-chrome` skill first. Call
   `mcp__claude-in-chrome__list_connected_browsers`. If more than one browser is connected, ask the
   user which one via `AskUserQuestion`, listing every connected browser plus the final option
   `"Open a confirmation screen in every connected Chrome extension and let me select the right one
   there."` — then call `select_browser`/`switch_browser` per their choice. If exactly one is
   connected, proceed with it directly. **If none are connected, this skill cannot run — do not
   fall back to a non-browser approach.** Stop, tell the user no Chrome browser is connected, ask
   them to open/connect the Claude in Chrome extension, and wait for them to confirm before
   retrying `list_connected_browsers`.

2. **Verify dev servers are up.** Check whether `http://localhost:8000` and `http://localhost:5173`
   are already serving (e.g. `curl -s -o /dev/null -w "%{http_code}" http://localhost:8000/docs`
   and similarly for `http://localhost:5173`). If either isn't responding, start them via
   `powershell -File scripts/dev.ps1` **in the background** (e.g. launch it as a background process
   rather than waiting on it synchronously — `dev.ps1` ends in a foreground `npm run dev` that never
   returns control to an invoking shell, so a synchronous launch will hang instead of reaching the
   poll below) — run from the repo root, this also clears any stale process holding `:8000` before
   starting — then poll every few seconds (up to ~60 seconds total) until both respond before
   proceeding — a single immediate check isn't enough, since `uvicorn --reload` and Vite's dev
   server both take a few seconds to come up. **If either still isn't responding after ~60 seconds,
   stop here and report the failure to the user instead of dispatching the subagent against a
   non-functional app.** `dev.ps1` waits for the backend itself and exits non-zero with the tail of
   the log if it never answers, so when the backend is the thing missing, read
   `logs/backend.err.log` and `logs/backend.out.log` and report what they actually say rather than
   just that the port was closed.

### Phase 2: Dispatch the subagent

3. **Launch `bug-bash-tester`:** `subagent_type: "bug-bash-tester"`, prompt: "Run your full bug
   bash against the running Siege Coach app and report your findings." If the user gave you a
   specific area to focus on this run (e.g. "focus on the replay coaching signals"), append that as
   an extra sentence — otherwise leave the category balance entirely up to the subagent. Also
   include in the prompt which browser you connected to in Phase 1 step 1 (its name/identifier from
   `list_connected_browsers`), so the subagent selects that same browser instead of an ambiguous
   default.

4. **Handle failure.** If the agent errors out, or its response doesn't contain a `## Findings`
   section, stop here and report the failure directly to the user — do not proceed to Phase 3.

### Phase 3: Present, confirm, file, save

5. **Verify before you relay.** Treat every finding as an unverified hypothesis until you have
   reproduced it yourself: read the file, run the query, call `/api/ask`, check the database. Cite
   the `file:line` or the literal output that establishes it. Cheap checks first: a code read or a
   SQL query costs nothing, while reproducing a narration claim costs real API spend and may not be
   deterministic. Correct the subagent where verification disagrees with its report, including its
   root-cause diagnosis, and drop anything that does not survive. Findings that cannot be
   reproduced deterministically are still worth filing when the user asks for them, but must be
   labeled as unverified in the issue body so nobody works them as settled fact.

6. **Present findings for confirmation.** Show the user the agent's full findings (the "Categories
   touched" list, the full findings table including the `Design verdict` column, and the overall
   assessment), with each finding's proposed severity as the subagent reported it, plus your own
   verification result per finding. Ask via `AskUserQuestion`: "Should I create the epic and these
   issues now, would you like changes first, or should I keep this report-only and not file
   anything?" **Do not create anything in GitHub before this confirmation.** Findings marked
   `Known — see #N` by the subagent are never candidates for filing. Present them only as
   context.

7. **On approval, file GitHub issues as one epic per run:**
   - Create the epic via `mcp__plugin_github_github__issue_write` (repo
     `milanmalhotra/Siege-Coach`): title `Epic: Bug Bash — <today's date, YYYY-MM-DD>`, labels
     `epic` + `bug`, body summarizing what was explored (the "Categories touched" list,
     approximate turn count, dev-server state from Phase 1) plus a short list of any
     known-duplicate findings for context.
   - Wire up the epic and every finding using the **`file-issue` skill**, which carries the gh
     syntax, the `P0`-`P3` severity mapping, and the Project #1 / Priority-field steps. Supply
     this run's dated epic as the parent — `file-issue` treats a caller-supplied epic as an
     override and will not reach for a theme epic.
   - If the user chose "file some," only run the above for the findings they selected.
   - If zero findings are approved for filing, skip epic creation entirely — no empty epic.

8. **Save an Obsidian note.** Use `mcp__obsidian__vault_write` to write
   `Project Reviews/YYYY-MM-DD-bug-bash.md` (today's date):
   - Title: `# Bug Bash — <today's date>`
   - The subagent's full findings report verbatim, with every heading demoted by exactly one level
     so it nests under the note's own top-level title instead of colliding with it: `## Findings`
     → `### Findings`, `### Categories touched` → `#### Categories touched`, `### Overall
     assessment` → `#### Overall assessment`. Demote every nested heading, not just the outermost
     one.
   - A closing line: if issues were filed, list the epic URL and each finding's resulting issue
     number; if the user declined filing (or approved none), state that explicitly — "report-only,
     nothing filed."
   - If the write fails because `Project Reviews/` doesn't exist yet, create the folder first via
     whatever Obsidian vault tool supports folder creation, then write again.

9. **Report back to the user.** Give the Obsidian note path, and either the epic + issue URLs
   created or confirmation that the run was report-only.

## Common mistakes

- Letting "the app is behaving as designed" suppress a finding, in the tester's report or in your
  own triage of it. The tester's standing instructions treat design intent as a diagnosis, never a
  defense, and its findings table carries a required `Design verdict` column for exactly this. A
  run that reports zero `Works as designed, design is wrong` rows across a long session is more
  likely to have deferred to the implementation than to have found nothing.
- Relaying the subagent's findings to the user, or filing them, without reproducing them yourself
  first. Verification has repeatedly overturned both severity and root cause, not just detail.
- Falling back to a non-browser approach (or proceeding anyway) when no Chrome browser is
  connected — this skill hard-stops in Phase 1 step 1 instead and asks the user to connect one.
- Dispatching `bug-bash-tester` before dev servers are confirmed up — a subagent exploring a
  non-functional app wastes its whole turn budget on connection errors instead of real bugs.
- Filing GitHub issues before showing the user the findings and getting explicit confirmation —
  this skill is not report-only like the other four review skills, but it is also not
  fire-and-forget; the confirmation gate in step 5 is mandatory every run.
- Filing a `Known — see #N` finding as a new issue — those are dedupe hits the subagent already
  found; present them as context only, never as filing candidates.
- Creating an epic when zero findings were approved for filing — skip epic creation entirely in
  that case rather than leaving an empty epic in the backlog.
- Forgetting the heading-demotion step when assembling the Obsidian note — same mistake documented
  in the other review skills; every nested heading needs to move down one level together.
- Reusing an existing epic (`#106`-`#109`, `#129`-`#133`) instead of creating a new dated one —
  each `/bug-bash` run always gets its own new epic, by design, so future runs never need a
  reuse-vs-new-epic judgment call.
- Also launching `backend-reviewer`/`frontend-reviewer`/`repo-hygiene-reviewer`/
  `domain-eval-reviewer`/`viz-coverage-reviewer` here — this skill is deliberately its own
  single-subagent flow, unrelated to the other 5 review agents.
