---
name: viz-coverage-review
description: Use when reviewing whether Siege Coach's chosen visualizations (charts/cards) genuinely serve the question a player asked — researches r6data/tracker.gg and broader dataviz patterns, launches the viz-coverage-reviewer subagent, and (unlike the other review skills) files a GitHub epic and prioritized sub-issues after explicit confirmation.
---

# Visualization Coverage Review

## Overview

Runs a visualization-coverage review of Siege Coach: is the chart/card shown for a given question
actually the one that helps a player, not just whether the numbers are correct (a separate,
already-established concern). Two phases split by who drives: the invoking session does live
browser research on reference sites (needs a real rendered page to see actual charts — plain
`WebFetch` can't do that for JS-heavy sites, and is not an acceptable substitute — a connected
Chrome browser is a hard prerequisite for this skill), then hands the findings to a dedicated
`viz-coverage-reviewer` subagent (creative `model: fable`) for codebase cross-referencing and
recommendations. Unlike `domain-eval-review`/`repo-hygiene-review`/`backend-frontend-review`, this
skill is **not** report-only — it creates a new GitHub epic and prioritized sub-issues for
confirmed findings, but only after showing you the findings and getting explicit confirmation
first.

## Procedure

### Phase 0: Preflight — Obsidian MCP

0. **Verify the Obsidian MCP connection before any other work.** Call
   `mcp__obsidian__vault_list` on the vault root. If the tool is absent from this session's
   registry or the call fails, hard stop: tell the user Obsidian is not running (or its MCP
   server is not connected) and ask them to start Obsidian and restart this session — the MCP
   tool registry is built at session start, so an Obsidian launched mid-session stays invisible.
   Do not do the review work first and discover the dead connection at save time, and do not
   fall back to writing the note anywhere else.

### Phase 1: Browser research (done here, in this session — not delegated)

1. **Connect to Chrome.** Load the `claude-in-chrome` skill first. Call
   `mcp__claude-in-chrome__list_connected_browsers`. If more than one browser is connected, ask
   the user which one via `AskUserQuestion`, listing every connected browser plus the final
   option `"Open a confirmation screen in every connected Chrome extension and let me select the
   right one there."`, exactly as that tool's own contract requires — then call
   `select_browser`/`switch_browser` per their choice. If exactly one is connected, proceed with
   it directly. **If none are connected, this skill cannot run — do not fall back to `WebFetch`.**
   Stop and tell the user no Chrome browser is connected, ask them to open/connect the Claude in
   Chrome extension, and wait for them to confirm before retrying
   `list_connected_browsers`. Do not proceed to step 2 until a browser is connected.

2. **Screenshot the reference sites.** For each URL below: navigate to it, take a screenshot of
   the main visualization area, scrolling and re-screenshotting to capture chart sections outside
   the initial viewport, and use the `zoom` action on any chart where fine detail matters. For
   each visualization you see, note: the chart type, what data it represents, and what question it
   seems to answer.
   - `https://r6data.com/replay-viewer.html`
   - `https://r6.tracker.network/r6siege/profile/ubi/GreasyJam/overview`
   - `https://r6data.com/stats?username=GreasyJam&platform=uplay`

   **If a URL fails to load** (404, error page, timeout, or otherwise unreachable): retry
   navigation once. If it still fails, stop and ask the user via `AskUserQuestion` for a working
   replacement URL for that site — do not silently skip the site, do not guess at a corrected URL
   yourself, and do not substitute a different page on the same domain without confirming with the
   user first. Resume step 2 with the replacement URL once given.

3. **Broaden the research.** Use `WebSearch` to find a handful of other R6S stat/coaching tools
   and general sports-analytics/esports-coaching dataviz patterns (not limited to R6S) for
   creative inspiration beyond the 3 named sites. Text descriptions are sufficient here —
   screenshots aren't required for this step.

4. **Write the Reference Visualization Catalog.** A markdown list, one entry per visualization
   pattern found in steps 2–3, each stating: chart type, what data it shows, and what question it
   answers. Every entry must be based on an actual screenshot taken in step 2 — since Chrome is a
   hard prerequisite (step 1), there is no degraded/text-only path here.

### Phase 2: Delegate to the subagent

5. **Launch the agent:** `subagent_type: "viz-coverage-reviewer"`, prompt: the Reference
   Visualization Catalog from step 4 (paste it in full), followed by exactly: "Run your full
   visualization coverage review and report your findings."

6. **Handle failure.** If the agent errors out or its response doesn't contain a `## Findings`
   section, stop here and report the failure directly to the user — do not proceed to steps 7-10.

### Phase 3: Present, confirm, file, save

7. **Present findings for confirmation.** Show the user the agent's full findings (every phase,
   every row), with a proposed priority per finding using CLAUDE.md's severity mapping (P0 =
   wrong output/data loss, P1 = breaks under realistic conditions, P2 = maintenance/scaling risk,
   P3 = minor/latent) — most visualization findings will land P2/P3 unless a chart is actively
   misleading (bump to P1).
   Ask via `AskUserQuestion`: "Should I create the epic and these issues now, would you like
   changes first, or should I keep this report-only and not file anything?" **Do not create
   anything in GitHub before this confirmation.**

8. **On approval, file GitHub issues:**
   - Create the epic: title `Epic: visualization coverage`, body summarizing the review's date and
     scope, labels `epic` + `enhancement`.
   - For each confirmed finding, create an issue: title = the finding's summary, body = the full
     finding (Category/Location/Why it matters/Recommendation), label `bug` for the
     `wrong-viz-type` category (an actively misleading chart is a real defect) or `enhancement` for
     `missing-viz`/`over-visualized`/`new-viz-opportunity` (backlog/design items, not broken
     behavior), plus its priority label (`P0`-`P3`); attach it as a native sub-issue of the new
     epic (`mcp__plugin_github_github__sub_issue_write`); add it to GitHub Project #1 via
     `gh project item-add 1 --owner milanmalhotra --url <issue-url>`; set its Priority field via
     `gh project item-edit` (look up the field and option ids first via
     `gh project field-list 1 --owner milanmalhotra --format json`) — mirroring CLAUDE.md's
     existing standing issue-tracking rules exactly.
   - `duplicate-of-known-issue` findings are never filed as issues — mention them in the epic body as context and in the Obsidian note, nothing more.
   - If the user declines to file, skip this step entirely — proceed to step 9 regardless.

9. **Save the research note to Obsidian.** Use `mcp__obsidian__vault_write` to write
   `Project Reviews/YYYY-MM-DD-viz-coverage-review.md` (today's date):
   - Title: `# Visualization Coverage Review — <today's date>`
   - The Reference Visualization Catalog from step 4, under `## Reference Visualization Catalog`
   - The agent's full response, with every heading demoted by exactly one level so it nests under
     the note's own top-level title: `## Findings` → `### Findings`, each `### Phase N: ...` →
     `#### Phase N: ...`, `### Overall assessment` → `#### Overall assessment`. Demote every
     nested heading, not just the outermost one.
   - A closing line: if issues were filed, list the epic URL and each finding's resulting issue
     number; if the user declined filing, state that explicitly and note the findings are
     report-only for now.
   - If the write fails because `Project Reviews/` doesn't exist yet, create the folder first via
     whatever Obsidian vault tool supports folder creation, then write again.

10. **Report back to the user.** Confirm the Obsidian note path, and either the epic/issue URLs
    created or that filing was skipped per their choice.

## Common mistakes

- Delegating the browser research to the subagent instead of doing it in this session — the
  subagent has no browser/web tools by design; Phase 1 must run here, where the live browser
  connection and any `AskUserQuestion` browser-selection step actually happens.
- Skipping the Phase 1 step 3 broader `WebSearch` because the 3 named URLs feel like enough — both
  the named sites and the broader research are required per the approved design.
- Filing GitHub issues before showing the user the findings table and getting explicit
  confirmation — this skill is not report-only like the other three review skills, but it is also
  not fire-and-forget; the confirmation gate in step 7 is mandatory every run.
- Re-flagging #55 (engagement map) or #60 (killfeed/scoreboard) as new findings — the subagent is
  instructed to check existing issues first, but skim its output for this before presenting to the
  user.
- Forgetting the heading-demotion step when assembling the Obsidian note — same mistake documented
  in the other 3 review skills; every nested heading needs to move down one level together.
- Falling back to `WebFetch` (or otherwise proceeding) when no Chrome browser is connected — this
  skill hard-stops in step 1 instead and asks the user to connect one. Never present a catalog
  built from text/markup as if it came from real screenshots.
- Silently skipping a reference site (or guessing a corrected URL) when one of the 3 named URLs in
  step 2 is dead — retry once, then stop and ask the user for a replacement URL instead.
- Also launching `backend-reviewer`/`frontend-reviewer`/`domain-eval-reviewer`/
  `repo-hygiene-reviewer` here — this skill is deliberately its own single-subagent flow.
