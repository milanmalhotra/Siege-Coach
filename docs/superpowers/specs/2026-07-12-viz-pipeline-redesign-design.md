# Viz Pipeline Redesign — Design Spec

**Date:** 2026-07-12
**Status:** Shipped in v3.29 (brainstorm 2026-07-06, resumed and completed 2026-07-12)
**Related issues:** #8 (umbrella — this spec resolves it), #57 (r6data research feeding this design),
#58 (kill-undercount caution), #60 (out-of-scope backend extension), #61 (narration round leak),
#55/#52/#54 (positional-data guardrail)

## Problem

The chat UI's visual panel (`siege_coach_frontend/src/vizspec.js` + `VizPanel.jsx`) picks charts
with a generic dtype-sniffing heuristic (`rowCards()`), which produces:

- **Zero visuals for match_detail** — the richest answer shape renders nothing ("Ask something
  to see visuals").
- **Meaningless bar charts** — "what's my K/D" bars the raw rank index; "am I improving" bars
  the season number.
- **Positional table truncation** — tables keep the first 6 columns positionally, dropping
  useful ones (`kd_ratio`) while keeping id-like ones (`season_id`).
- **Raw identifiers in the UI** — "rank 22" where a user should see "Platinum 5".

All verified live against the running app (2026-07-06 and 2026-07-12 sessions). The 2026-07-12
r6data research (notes in a comment on #57) benchmarked how a mature Siege stats product
presents the same data and directly informed the decisions below.

## Approach (locked 2026-07-06, "Approach B")

**No backend/API contract changes.** Every answer already carries enough routing information
(`result.source`, `result.live_meta.stat_type`) to know its shape. `vizspec.js` gains a shared
`structuredCards(result)` engine driven by a per-shape **descriptor table**; unknown shapes
(the historical free-form-SQL path) fall through to a tightened version of today's heuristic.
`VizPanel.jsx` stays a dumb renderer mapping `card.kind` → component.

**Chart library: Apache ECharts** (`echarts` + `echarts-for-react`), replacing the hand-rolled
`RadarChart.jsx`, `GaugeTiles.jsx`, and `BarRows.jsx`. Chosen over Recharts because ECharts has
native radar-with-tooltips, line, and bar types matching this app's card kinds (Recharts lacks a
native gauge, and the gauge kind is being repurposed anyway). Also fixes a known bug: the
hand-rolled radar's fixed-size SVG viewBox clips axis labels regardless of card width.

## Card kinds

| Kind | Renderer | Used for |
|---|---|---|
| `radar` | ECharts radar w/ tooltips | Impact Score (evaluation). The redundant `gauges` copy of the same axes is removed from this view. |
| `bars` | ECharts horizontal bars | Entity comparisons: per-round K/D, top-N operators, playlist comparisons. |
| `line` | ECharts line + point markers | Trends over time (season_history) — the only chart r6data uses anywhere. |
| `tiles` | plain HTML (generalized from GaugeTiles) | KPI stat-tile rows: single-value shapes, headline numbers, engagement-outcome counts. |
| `rank` | plain HTML | Rank identity card: tier icon/name + RP, max-rank subtitle. Tier name derived from `rank_points` via a small static RP→tier map in the frontend (Ranked 2.0 thresholds are deterministic: 100 RP per division from Copper 5 at 1,000). |
| `table` | DataTable (kept, plain HTML) | Multi-row/many-column data; the fallback default. |
| `feed` | plain HTML list | Play-by-play strings, grouped by round. |

**Semantic color rules** (from the dataviz research): green/red for win/loss and
positive/negative deltas, rank-tier colors on the `rank` card, all cards themed for both light
and dark modes.

## Per-shape descriptor mappings

Dispatch key: `result.source`, refined by `result.live_meta.stat_type` for `live`.

| Shape | Cards (in order) |
|---|---|
| `live / stats` | `rank` card per playlist row + `tiles` row (K/D, kills, deaths, W/L when present) |
| `live / account_info` | `tiles` (level, XP, profile fields) |
| `live / playtime` | `tiles` (total + per-mode hours) |
| `live / operator_stats` | `bars`, question-aware metric selection (below) + `table` |
| `live / season_history` | `line` (K/D and RP across seasons, x = season) + `table` (season, rank, KD, WR — r6data Seasons-tab pattern) |
| `live / ban_status` | `tiles` (status text tile, no chart) |
| `live / evaluation` (`result.scores`) | `radar` per side (existing behavior, minus the gauges copy) |
| `replay_match_history` | `tiles` summary strip (matches, total kills/deaths, K/D) + `table` of matches (map, mode, score, kills, deaths, accuracy). **No W/L column:** `blue_score`/`orange_score` are lobby team colors — which team the player was on is not in the payload, so a win/loss claim is not deterministically derivable (deterministic-presentation rule). |
| `replay_match_detail` | 5 cards, all client-side from the existing payload: ① headline `tiles` (final score — no W/L claim, same reason as above — personal K-D, accuracy, clutch count, computed from `rounds`), ② `bars` per-round kills vs deaths (grouped), ③ `tiles` engagement-outcome counts (reduce over `engagements[].outcome`; the payload's engagements are already filtered to the asking player), ④ `table` round detail (round, side, operator, weapon, K/D, HS%, accuracy, clutch), ⑤ `feed` play-by-play (flat list — the payload's strings carry no round attribution) |
| `sql` (historical) | tightened fallback heuristic (below) |
| `out_of_scope` / `error` | no viz (unchanged) |

**Question-aware metric selection (operator_stats):** K/D and win rate are independent stats,
not substitutes — which one gets charted depends on the question, which `answerToVizSpec()`
already receives. A deterministic keyword matcher (no LLM call): question mentions K/D or
kills → K/D bars; mentions win rate / wins → win-rate bars; mentions both or neither ("who's
my best operator?") → **both** bar cards. The `table` card always carries the full stat set
regardless.

Mechanical rules:

- **Round numbers render 1-based** (`round_number + 1` → "R1, R2, …") in tables and bar axes.
  The narration-prose side of the same leak is #61, not this project.
- **Descriptors declare fields by name** (label field, ordered metric fields, formatter hints:
  `pct`, `ratio`, `count`). A card whose declared fields are absent from the rows is **skipped**,
  never rendered empty. If *all* cards for a shape skip, fall through to the tightened fallback
  (so an unexpected shape still gets a table) rather than showing nothing.

## Tightened fallback heuristic (`sql` source)

Replaces `rowCards()`'s current logic:

1. **Column classification by name pattern.** Denylist for chart metrics: `*_id`, `id`, bare
   `rank`, bare `season`, `*_number`. Prefer-list, ranked ahead of other numerics: `*_pct`,
   `*_rate`, `*_ratio`, `kd*`/`*_kd`, `avg_*`, `total_*`.
2. **Bar card only on confidence.** Render `bars` only when a string label column with unique
   values exists AND a preferred-or-neutral (non-denylisted) numeric metric varies across rows.
   Otherwise: table only. A correct table beats a wrong chart.
3. **Smarter table truncation.** When >6 columns: drop denylisted/id-like columns first, keep
   the label column and preferred metrics, then truncate. Null rendering (`—`) and the 8-row cap
   stay as today.

## Error handling

- `answerToVizSpec()` contract unchanged: returns `null` on `error` / `out_of_scope` / no
  cards; the panel shows its empty state.
- Per-card skip-on-missing-fields as described above; whole-shape fallback to the heuristic.
- Never blocks or breaks the text answer — mirrors the backend's "never raise" live-data
  contract at the presentation layer.

## Testing

- `vizspec.test.js` (vitest, pure logic — no ECharts rendering, consistent with the repo's
  existing "vitest for pure logic only" policy): one describe-block per descriptor shape, using
  fixture rows copied from real captured answers (live stats row and match_detail payload from
  the 2026-07-12 session). Fallback cases: denylisted-metric-only → table-only; id-column
  dropping in truncation; missing-field card skipping; all-cards-skip → fallback.
- The RP→tier map gets boundary-value tests (division edges, top/bottom of the ladder,
  legacy-MMR rows if present).
- The operator_stats question-keyword matcher gets its own cases: K/D-phrased, win-rate-phrased,
  both, neither (→ both cards), and case/punctuation variants ("k/d", "KD", "win rate", "winrate").
- ECharts wrapper components get no unit tests; verification is visual against the running app
  using the same four questions exercised in the #57 session (last-match, rank/K-D,
  improvement-trend, operator comparison).
- Eval suites are unaffected (this is presentation-only), but the browser smoke pass should be
  repeated after implementation.

## Out of scope (tracked elsewhere)

- **Backend shape extensions** — full-lobby per-round scoreboard and a timestamped killfeed:
  #60 (which also notes #58 — kill counts in stored rows are parser-version-dependent — should
  be understood before a killfeed ships).
- **Positional/map-overlay viz** — blocked upstream, #55/#52/#54 guardrail.
- **Narration changes** — including the "Round 0" prose leak, #61.
- **The historical path's SQL generation itself** — this spec only changes how its rows render.
