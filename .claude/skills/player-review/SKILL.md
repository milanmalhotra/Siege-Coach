---
name: player-review
description: Use when you want to know whether a real Rainbow Six Siege player would actually get good answers out of the running app, judged with no knowledge of the code. Launches a black-box subject-matter-expert tester that only sees the screen, catching domain errors like an operator on the wrong side, an impossible stat, an unreadable chart, or coaching advice that is tactically worthless. Complements bug-bash, which tests the same app as a QA engineer with full repo and database access.
---

# Player Review

## Overview

Runs a black-box usability and correctness review of the **running** Siege Coach app, from the
seat of an avid Rainbow Six Siege player who has never seen the codebase.

Launches one saved subagent, `siege-player-tester`, whose tool list is deliberately restricted to
the browser. It has no `Bash`, no file reads, no `gh`, no database, and no access to the network
tab or the console. It judges entirely from what is rendered on screen, using real Siege domain
knowledge as its standard of truth.

### How this differs from `bug-bash`

Both drive the live app and both treat a wrong answer as a wrong answer. They catch different
things, so run whichever matches the question you are asking.

| | `bug-bash` | `player-review` |
|---|---|---|
| Tester's identity | QA engineer | Siege player |
| Repo, database, network tab | Full access | None |
| Standard of truth | The underlying rows | Knowledge of the game |
| Best at | Numbers that are subtly wrong but traceable | Answers that are wrong on their face, or useless, or unreadable |
| Blind to | Nothing much, but it can rationalize a bad design as intended | Any wrong number that happens to look plausible |

Because the tester cannot verify anything, **you must**. Phase 4 is not optional and is the
largest part of your job in this skill.

## Procedure

### Phase 1: Make the app testable

1. **Connect to Chrome, and do this before anything else,** because the entire run is browser
   driven and nothing else in this skill is worth doing if it fails. Load the `claude-in-chrome`
   skill, then call `mcp__claude-in-chrome__list_connected_browsers`.
   - If it returns an empty list, stop immediately. The Chrome extension is not connected, and
     only the user can fix it. Tell them to open Chrome with the Claude extension installed from
     `https://claude.ai/chrome`, signed in to the same account as Claude Code, restarting Chrome
     if it was installed just now. Do not start the dev servers first and discover this
     afterwards.
   - If more than one browser is connected, ask the user which to use and note its identifier so
     you can pass it to the agent.
2. **Check the servers.** `curl -s -o /dev/null -w "%{http_code}" http://localhost:8000/api/app-config`
   and the same against `http://localhost:5173`. If either is down, start both with
   `powershell -File scripts/dev.ps1` from the repo root, run in the background, and wait for the
   backend to answer on 8000 before continuing. Note that `dev.ps1` holds the terminal, since the
   Vite dev server runs in the foreground.
3. **Confirm the app has data**, by querying Postgres rather than by asking the API. Do not use
   `/api/ingest-status` for this. It reports the progress of an ingestion that is currently
   running, so it returns `state: idle` with `matches_done: 0` on a perfectly well-stocked
   database, and Example Data mode skips `/api/setup` altogether. From the repo root:

   ```
   venv/Scripts/python -c "from dotenv import load_dotenv; load_dotenv(); from siege_coach_backend.data.connection import get_conn; c = get_conn().cursor(); [ (c.execute(q), print(n, c.fetchone()[0])) for n, q in [('replay_matches', 'select count(*) from replay_matches'), ('round_performance', 'select count(*) from round_performance')] ]"
   ```

   `load_dotenv()` is required. `get_conn()` reads `DATABASE_URL` from the environment and falls
   back to a passwordless local URL that will not authenticate. Stop and tell the user only if
   both counts are zero, because a tester asking about matches that do not exist produces a
   report full of false findings.

### Phase 2: Work out what to tell the agent

4. **Decide which player identity the run uses.** The active profile lives in browser
   `localStorage` under `sc-profile`, not on the server, so you cannot read it from here.
   Default to **Example Data mode**, which starts the app as `GreasyJam` against the seeded
   matches with no gamertag or replay folder needed. It is repeatable and costs no live API
   calls to set up. If the user wants their own account tested instead, use that gamertag and
   say so in the launch prompt.
5. **Compute the live-question allowance.** From the repo root:

   ```
   venv/Scripts/python -c "from siege_coach_backend.data.live_budget import get_usage, CAPS, SAFETY_FRACTION; u = get_usage(); print({t: int(CAPS[t] * SAFETY_FRACTION) - u.get(t, 0) for t in CAPS})"
   ```

   Budget roughly five API calls per live-player question. That figure is a deliberately
   conservative assumption rather than a measured constant, so treat it as a ceiling. Take the
   smaller of the hour and day headroom, divide by five, and clamp the result to at most six
   questions. If the allowance lands at zero, tell the agent it may ask none, and record in the
   final report that the live-data surface went untested this run.

### Phase 3: Dispatch

6. **Launch `siege-player-tester`** with `subagent_type: "siege-player-tester"`. The prompt must
   carry exactly four things and nothing else. Do not summarize the app, describe its
   architecture, name its intents, or hint at what you expect it to find, because every one of
   those leaks the design knowledge the whole exercise depends on withholding.
   - Which browser to select, if more than one is connected.
   - Which player the app is set up for, and whether that is example data or a real account.
   - How many questions about live current stats it may ask.
   - Optionally, an area to weight this run toward, phrased as a player would (for example
     "spend more of your time on questions about your own recent matches"), if the user asked
     for one.
7. **Handle a failed run.** If the agent errors out, or its reply has no `## Findings` section,
   do not paper over it. Say what happened and ask the user whether to rerun.

### Phase 4: Verify before you believe any of it

8. **Treat every finding as an unverified hypothesis.** The tester could not check a single
   number, and its report says so. Your job is to establish which findings are real, and this is
   where this skill earns its keep. For each row:
   - Reproduce it. Send the same question to `http://localhost:8000/api/ask` with `curl`, or
     replay it in the browser yourself.
   - Trace the number. Run the query against Postgres, or read the code path that produced it,
     and establish whether the value is actually wrong.
   - Classify the outcome as one of: **Confirmed**, the app is wrong; **Confirmed design flaw**,
     the app does exactly what it was built to do and the result still fails the player; **Not
     reproducible**; or **Tester error**, where the agent's own Siege knowledge was mistaken.
     That last category is real and expect to see it, since the agent is confident by design.
   - Record how you established each verdict, naming the file, line, query or command. Never
     write "verified" without saying what you actually did.
9. **Dedupe against the backlog.** `gh issue list --repo milanmalhotra/Siege-Coach --state open
   --limit 100`, plus a targeted `--search` for anything that smells already-known. Mark matches
   as `Known, see #N`.

### Phase 5: Present, confirm, file

10. **Show the user the full picture** before filing anything. Give them the tester's own findings
    table, your verdict and evidence for each row, and both closing paragraphs in the player's
    voice, which are often the most useful output of the whole run. Then ask whether to file
    issues. Do not file anything without an explicit yes.
11. **On approval, file one epic per run** with a sub-issue for each confirmed finding, using the
    `file-issue` skill for the label, priority and Project syntax. Map player impact to priority
    as a starting point, then adjust on the evidence: `Misleading` is a P0 or P1 because the app
    is telling a player something untrue, `Unanswered` and `Unreadable` are usually P1 or P2,
    `Unhelpful` is a P2, and `Cosmetic` is a P3. Do not file rows that came back Not reproducible
    or Tester error.

### Phase 6: Save the report

12. **Write the note directly with the `Write` tool.** Do not use the Obsidian MCP server and do
    not check whether Obsidian is running. The path is
    `C:\Users\mnm04\Desktop\Siege Coach Brain\Project Reviews\YYYY-MM-DD-player-review.md`.
    Include the app version tested, the player identity and live allowance used, the tester's
    verbatim findings table, your verification verdict and evidence per row, the two closing
    paragraphs quoted as written, and any issue URLs filed.
13. **Report back** with the note's full path and the epic and issue URLs, if any were created.

## Common mistakes

- **Leaking the design into the launch prompt.** The moment you tell the agent what the app is
  supposed to do, it starts grading against intent instead of against the game, and it becomes a
  worse copy of `bug-bash-tester`. Keep the prompt to the four items in step 6.
- **Relaying findings without verifying them.** The tester is articulate and confident and cannot
  check its own work. Some of its findings will be wrong about Siege, not about the app.
- **Dismissing a finding because the code is correct.** If the tester could not understand a
  chart, or the answer did not address the question, the code being correct is the diagnosis, not
  a rebuttal. File it as a design flaw.
- **Burning the live API budget.** Compute the allowance in step 5 before dispatching, never
  after.
- **Filing the closing paragraphs as an issue.** They are judgment, not a defect. They belong in
  the Obsidian note and in what you tell the user.
