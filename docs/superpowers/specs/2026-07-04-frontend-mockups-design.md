# Frontend Mockups — Figma Design Brief (Phase 3.5.3 UI iteration)

**Status:** DONE — mockups generated and user-approved on 2026-07-04.

**Deliverable:** https://www.figma.com/design/nyO35qpp4AfdisYThGwH2U
("Siege Coach — Chat UI Mockups": 6 dark frames, 6 light frames, Foundations reference page.)

## Outcome notes (recorded after generation)

- The provisional visual language below survived review unchanged; final palette values are on
  the file's Foundations page. Fonts as specced: Rajdhani (headings/labels), Inter (body),
  JetBrains Mono (data/paths). Light accent deepened to `#D97E06` for contrast on white.
- The Clean Light frames are **derived**: cloned from the dark frames with every solid color
  remapped through an exact dark→light palette map. Future edits to the dark frames don't
  propagate — change both themes together (easiest via the same scripted remap) or they drift.
- Generation hit Figma's Starter-plan MCP limit (6 tool calls/month) two frames in; the user
  upgraded to Figma Pro mid-session to continue. Worth knowing before any future Figma MCP work
  on this project: rate limits are per-plan, and `generate_figma_design` is exempt.

**Context:** Phase 3.5.3a shipped a deliberately barebones React chat UI (`frontend/src/App.jsx`)
— unstyled, single view, no welcome screen — and its spec explicitly deferred visualization to a
future pass. This spec designs that next UI iteration as **Figma mockups only**; no frontend code
changes are in scope for this pass. Implementation of the designed UI is a separate future phase.

## Deliverable

One new Figma file, **"Siege Coach — Chat UI Mockups"**, produced via the Figma MCP server
(direct generation from this brief, iterated against user feedback). Desktop-only, frames at
1440×900. No mobile/responsive frames — this is a personal local tool.

Generation order: dark theme first (flagship look), review with the user, then generate the light
theme incorporating any corrections, so fixes are never made twice.

## User flow being designed

1. **Welcome screen** — asks for gamertag and replay folder path
2. On submit → brief **scanning state** (replay ingestion runs), then →
3. **Chat screen** — a single centered prompt box, empty-conversation state
4. On first question submitted → layout **splits**: chat docks to the **left** (~45% width),
   a **visualization panel** appears on the **right** (~55%) showing charts/graphs/imagery that
   help the user understand the answer

## Visual language (provisional — to be reviewed against real frames)

The user confirmed the direction in text but explicitly wants to re-review colors/fonts once the
actual mockups exist. Treat everything in this section as a starting point, not a locked decision.

### Dark tactical theme
- Background deep charcoal `#121417`; panels one step lighter `#1B1F24`
- Flat, hard-edged: thin 1px borders instead of drop shadows; small corner radii (4–6px)
- Accent: Siege orange `#F2A33C`, used sparingly — primary buttons, active states, chart highlights
- Text: off-white primary, cool gray secondary
- Charts: orange primary series, steel-blue secondary, near-invisible gridlines

### Clean minimal light theme
- Background white; panels very light gray `#F7F8FA` with soft borders
- Same orange accent, slightly deepened for contrast on white — one accent across both themes ties
  them together as one product
- Identical typography and spacing to dark theme; only colors and border treatment change (this is
  also what makes a runtime theme toggle cheap to implement later)

### Shared
- Typography: geometric/condensed sans for headings (Rajdhani-style, military HUD flavor); clean
  neutral sans (Inter) for body and data; monospace for SQL/data snippets
- 8px spacing grid
- Chat bubbles: user's questions right-aligned, coach's answers left-aligned
- A theme toggle sits quietly in a top corner from the chat screens onward

## The screens — six frames per theme, twelve total

1. **`01-welcome`** — Centered card on an empty background: "Siege Coach" wordmark, one-line
   tagline, gamertag input, replay folder path input, "Start coaching" button. Nothing else on
   screen.
2. **`02-welcome-errors`** — Same card showing both validation states simultaneously (a mockup
   convenience; the real UI would show them independently): folder path input outlined in red with
   "Folder not found or contains no .rec files"; gamertag input with "Gamertag not found on
   Ubisoft servers".
3. **`03-welcome-scanning`** — Card swaps to a progress state: "Scanning replays…", progress
   indicator, running count ("14 rounds ingested"). In the real flow this auto-advances to chat.
4. **`04-chat-centered`** — Empty-conversation state: big centered prompt box (ChatGPT-new-
   conversation style), greeting above it ("What do you want to know, [gamertag]?"), 3–4 example
   question chips below (e.g. "How did I perform last match?", "What's my best operator?"). Chips
   double as onboarding and as a hint at what the agent can answer.
5. **`05-split-view`** — The main screen. Chat column docked left (~45%): message history, input
   pinned at bottom. Viz panel right (~55%): stacked cards — score radar (evaluation dimensions),
   bar chart (e.g. win rate by operator), compact data table of returned rows, map card with
   imagery. Panel header indicates which question the visuals belong to.
6. **`06-split-view-evaluation`** — Same layout, evaluation-style answer active: radar front and
   center plus gauge tiles for individual scores. Demonstrates that the panel adapts to answer
   type rather than always showing all four viz kinds at once.

## Figma file organization

- **Page 1: Dark Tactical** — the six frames left-to-right in flow order
- **Page 2: Clean Light** — the same six frames, same order
- **Page 3: Foundations** — one reference frame with color swatches, both fonts, and the spacing
  scale, so the palette can be reviewed in isolation

## Decisions made during brainstorming

- **Chat left, viz right** in the split view (the original request's "chat shifts right" wording
  was ambiguous; resolved via layout previews).
- **Two themes with a toggle**, not one: dark tactical + clean minimal light.
- **Figma designs** as the deliverable — not an HTML prototype, not both.
- **Welcome flow includes validation error states and the scanning state** (submit → scan → chat),
  matching how replay ingestion actually works.
- **Direct generation** (approach 1) over design-system-first (overkill for a 3-screen mockup) and
  code-first-push-to-Figma (inverts the point of mocking up — layout experiments should be cheap).

## Out of scope

- Any frontend code changes — `frontend/` is untouched by this pass
- Mobile/responsive frames
- Designing the 3.5.3b public-demo variant
- Chart library selection or any implementation decisions (a future implementation phase reads
  these mockups as its input)

## Success criteria

The user can look at the Figma file and say "yes, build this" — or mark up exactly what to change.
The mockups are complete enough that a future implementation phase needs no new layout decisions,
only engineering ones.
