# Season History Playlist Split — Design Spec

**Date:** 2026-07-04
**Status:** Shipped in v3.17 (brainstormed with user; Option C chosen from three candidates)
**Branch:** `season-playlist-split`

## Problem

The live `season_history` path mixes playlists. The r6data `seasonsStats` payload returns one
segment per (season, playlist) pair — ranked, quick-match, standard, event, arcade, dual-front —
but `normalize_live_rows()` in `agent/live_stats.py` flattens every segment into a row carrying
only `season` and `season_name`. Downstream consumers (the season-history answer path, v3.16's
rows narration, the future viz panel) therefore see multiple indistinguishable rows per season
with wildly different numbers and no way to tell which is ranked.

Evidence from the cached payload for `greasyjam`/`uplay` (fetched 2026-07-03): 59 segments,
15 of 18 seasons have 2–5 segments across playlists. Distribution of
`attributes.sessionType`: ranked ×18, quick-match ×18, event ×8, standard ×8, arcade ×3,
dual-front ×2, quickplay ×1, plus 1 segment with no gamemode/sessionType at all and 6 segments
with `season: null` (already excluded by the normalizer).

Concretely: "did I improve in season 41?" currently feeds four season-41 rows (ranked,
quick-match, and two others) into the answer with no labels. Any conclusion is blended across
modes.

This was flagged as known-open item (2) in the v3.16 changelog entry.

## Decision

**Option C — deterministic filtering plus a preserved label.** Filter rows to one playlist in
code (default `ranked`), and stamp every row with its `playlist` so the rows stay
self-describing for narration ("in ranked, …") and future chart grouping.

Rejected alternatives:

- **A — label only, let the LLM sort it out.** Smallest diff, but pushes per-question
  correctness onto the row-shaping/narration LLM steps, with 59 labeled rows as noisy input.
- **B — filter without the label.** Correct, but rows lose self-description just after v3.16
  made rows the direct input to narration and the planned viz panel.

## Design

### 1. Normalizer (`agent/live_stats.py`)

In the `season_history` branch of `normalize_live_rows()`, add one field per row:

```python
"playlist": attrs.get("sessionType"),
```

Values observed: `ranked`, `quick-match`, `standard`, `event`, `arcade`, `dual-front`,
`quickplay`. The existing `season is None` exclusion stays. A segment with a valid season but
`sessionType: null` keeps `playlist: None` — it is excluded by the default filter downstream
(section 3) rather than silently blended.

The normalizer stays a pure payload-shape function: it labels, it does not filter.

### 2. Router (`agent/router.py`)

The classification JSON gains one field:

```
"playlist": string or null
```

Prompt rule (kept minimal): set `playlist` only when the question explicitly names a
playlist/mode — "ranked", "quick match" / "quick play" / "casual" (all → `quick-match`),
"standard", "event", "arcade", "dual-front" — normalized to the `sessionType` spelling above.
(The lone legacy `quickplay` segment value is not router-addressable; it is treated like any
other non-matching playlist and filtered out.) Otherwise `null`
(a default is applied later, same convention as `platform`). No behavior change for
`historical` or `out_of_scope` intents.

`classify_intent()`'s returned dict and its parse-failure fallback both gain
`"playlist": None`.

### 3. Filtering (live answer path in `agent/agent.py`)

For `stat_type == "season_history"` only, after normalization:

- Filter rows to the requested playlist; when the router returned `null`, default to
  `"ranked"`. In Siege, "how's my rank / am I improving" almost always means ranked, and this
  keeps the correctness decision deterministic instead of per-question LLM judgment.
- If the filter leaves zero rows (e.g. "my dual-front season history" when no dual-front
  segments exist), return an honest error — `"no {playlist} season data for this player"` —
  following the existing `{"error": ...}` convention. Never fall back to mixed rows.

Filtering lives in the answer path, not the normalizer, so cached payloads keep full fidelity
and a future "compare my ranked vs casual trend" feature filters differently without a
schema/cache change.

### 4. Tests and eval

- Unit tests: normalizer stamps `playlist` correctly (including the `sessionType: null`
  segment); filter selects the requested playlist; filter defaults to ranked; zero-match filter
  returns the error, not mixed rows; router extraction round-trips a named playlist and returns
  `null` when none is named.
- Re-run the live smoke eval. Any season-history eval case whose expected answer was computed
  from mixed rows must be re-seeded; **the score may shift**, because previous expected values
  could blend playlists. This is a correction, not a regression — record the before/after in
  CHANGELOG.md per house rules.

## Out of scope (stated deliberately)

- The `stats` stat_type has a cousin of this problem: its rows keep a `board` label but are
  never filtered by it. Known item, not touched here.
- "Last N matches" routing (known-open item (1) from v3.16) — separate spec, brainstormed next.
  Candidate architecture there (SQL views over the replay tables) does not apply to this bug:
  season history is raw API JSON normalized in Python, not relational data.
- Restructuring `live_stats_cache` into relational tables. YAGNI until a real question needs
  cross-source joins over live data.

## Error handling summary

| Case | Behavior |
|------|----------|
| Question names no playlist | Default to `ranked` |
| Question names a playlist with no segments | `{"error": "no {playlist} season data ..."}` |
| Segment has season but no sessionType | Row labeled `playlist: None`, excluded by any filter |
| Router JSON parse failure | Existing historical fallback, now with `playlist: None` |
