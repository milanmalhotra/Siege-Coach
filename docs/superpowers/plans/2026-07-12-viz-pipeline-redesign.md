# Viz Pipeline Redesign Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the frontend viz panel's dtype-sniffing chart heuristic with a descriptor-driven card engine (per answer shape) rendered by ECharts + plain-HTML cards.

**Architecture:** `vizspec.js` becomes a thin dispatcher: evaluation scores → radar; known shapes (keyed on `result.source` + `result.live_meta.stat_type`) → `descriptors.js` builders; anything else with rows → `fallback.js` tightened heuristic. `VizPanel.jsx` maps `card.kind` → renderer. Pure card-building logic is unit-tested with vitest; ECharts option builders are pure functions and also tested; React components are not unit-tested (repo policy: vitest for pure logic only).

**Tech Stack:** React 18, Vite 5, vitest 2, `echarts` + `echarts-for-react` (new deps).

**Spec:** `docs/superpowers/specs/2026-07-12-viz-pipeline-redesign-design.md` — read it first.

## Global Constraints

- All work under `siege_coach_frontend/` — **zero backend changes**.
- Run tests from `siege_coach_frontend/`: `npm run test` (vitest run). All tests must pass at the end of every task.
- Vitest is for **pure logic only** — never test React components or ECharts rendering.
- No positional/map visualizations of any kind (#55 guardrail).
- Round numbers render 1-based everywhere (`round_number + 1` → `R1`).
- No W/L claims for replay matches: `blue_score`/`orange_score` are lobby colors, the player's team is unknown.
- Commit after every task (feature branch `viz-pipeline-redesign`; the spec is already committed there).

## Card shape contracts (all tasks must match these exactly)

```js
// tiles: KPI stat-tile row
{ kind: 'tiles', title: string|undefined,
  tiles: [{ label: string, value: string, tone: 'good'|'bad'|undefined }] }

// rank: rank identity card
{ kind: 'rank', title: string, tier: string, points: string, sub: string|undefined }

// bars — EITHER single-series (horizontal) OR grouped (vertical), never both:
{ kind: 'bars', title: string, rows: [{ label: string, value: number, display: string }] }
{ kind: 'bars', title: string, x: [string], series: [{ name: string, values: [number] }] }

// line: trend chart (each series gets its own y-axis; max 2 series)
{ kind: 'line', title: string, x: [string], series: [{ name: string, values: [number|null] }] }

// feed: flat text feed
{ kind: 'feed', title: string, items: [string] }

// table: unchanged from today
{ kind: 'table', title: string, columns: [string], rows: [[string]] }

// radar: unchanged from today
{ kind: 'radar', title: string, total: number, axes: [{ label: string, value: number }] }
```

## Input shapes (verified against the backend 2026-07-12 — do not re-derive)

- `live/stats` rows: `{board, season_id, rank, rank_points, max_rank_points, kills, deaths, wins, losses}` (possibly multiple seasons per board — use the max `season_id` row per board)
- `live/account_info` rows: `[{level, xp, platforms: [str]}]`
- `live/operator_stats` rows: `{operator, side, kd, win_percent, headshot_percent, kills, deaths, rounds_played, matches_played, first_bloods, first_deaths, clutches, clutches_lost, match_win_percent}`
- `live/ban_status` rows: `[{is_banned, ban_count, reasons: [str], most_recent_ban_date}]`
- `live/season_history` rows (already playlist-filtered by backend): `{season, season_name, playlist, matches_played, matches_won, matches_lost, kd_ratio, rank_points, max_rank_points}`
- `live/playtime` rows: `[{total_hours_played, operator_count}]`
- `replay_match_history` rows: `{match_id, played_at, map, mode, blue_score, orange_score, rounds_played, kills, deaths, shots_fired, shots_hit, shot_accuracy_pct}`
- `replay_match_detail`: `result.match_detail = {match_id, played_at, map, mode, blue_score, orange_score, rounds: [{round_number, side, operator, primary_weapon, secondary_weapon, kills, deaths, shots_fired, shots_hit, shot_accuracy_pct, headshots, headshot_pct, is_clutch}], engagements: [{round_number, player_a, player_b, first_shooter, winner, outcome, is_trade}], play_by_play: [str]}` — `rounds`/`engagements` are already filtered to the asking player; `play_by_play` strings have no round attribution
- evaluation: `result.scores` — either flat `{operator, side, total, components: {key: {value, weight, tier}}, excluded_components}` or `{attacker: flat|null, defender: flat|null}`
- CSS theme vars (both `:root[data-theme='dark']` and `light` blocks in `src/theme.css`): `--bg --panel --inset --border --text --text-dim --accent --accent-contrast --error --chart-2 --bubble-user --bubble-user-border`

---

### Task 1: Dependencies + theme tokens

**Files:**
- Modify: `siege_coach_frontend/package.json` (via npm install)
- Modify: `siege_coach_frontend/src/theme.css`

**Interfaces:**
- Produces: `echarts` + `echarts-for-react` importable; CSS var `--good` in both themes (later tasks read it for win/positive coloring; `--error` doubles as the "bad" tone).

- [ ] **Step 1: Install ECharts**

Run from `siege_coach_frontend/`:
```bash
npm install echarts echarts-for-react
```
Expected: both appear under `dependencies` in `package.json`.

- [ ] **Step 2: Add the `--good` token to both theme blocks**

In `src/theme.css`, change the dark block line
```css
  --error: #e5484d; --chart-2: #5b8db8;
```
to
```css
  --error: #e5484d; --good: #46a758; --chart-2: #5b8db8;
```
and the light block line
```css
  --error: #c93438; --chart-2: #3f6e99;
```
to
```css
  --error: #c93438; --good: #2f8a44; --chart-2: #3f6e99;
```

- [ ] **Step 3: Verify build and existing tests**

Run: `npm run build` → exits 0. Run: `npm run test` → all existing tests pass.

- [ ] **Step 4: Commit**

```bash
git add package.json package-lock.json src/theme.css
git commit -m "feat(viz): add echarts deps and --good theme token"
```

---

### Task 2: RP→tier map (`rankTiers.js`)

**Files:**
- Create: `siege_coach_frontend/src/rankTiers.js`
- Test: `siege_coach_frontend/src/rankTiers.test.js`

**Interfaces:**
- Produces: `tierFromRankPoints(rankPoints) -> string` — e.g. `3041 → 'Platinum 5'`, `null → 'Unranked'`.

Ranked 2.0 thresholds are deterministic: divisions are 100 RP wide starting at Copper 5 = 1,000; tiers of 5 divisions each in order Copper, Bronze, Silver, Gold, Platinum, Emerald, Diamond; Champions is everything ≥ 4,500 (no divisions). Verified against live data this session: 3,041 → Platinum 5 and 3,175 → Platinum 4, matching r6data's rendering of the same profile.

- [ ] **Step 1: Write the failing tests**

```js
// src/rankTiers.test.js
import { describe, it, expect } from 'vitest'
import { tierFromRankPoints } from './rankTiers.js'

describe('tierFromRankPoints', () => {
  it('maps observed live values like r6data does', () => {
    expect(tierFromRankPoints(3041)).toBe('Platinum 5')
    expect(tierFromRankPoints(3175)).toBe('Platinum 4')
  })
  it('handles division boundaries', () => {
    expect(tierFromRankPoints(1000)).toBe('Copper 5')
    expect(tierFromRankPoints(1099)).toBe('Copper 5')
    expect(tierFromRankPoints(1100)).toBe('Copper 4')
    expect(tierFromRankPoints(1500)).toBe('Bronze 5')
    expect(tierFromRankPoints(4499)).toBe('Diamond 1')
    expect(tierFromRankPoints(4500)).toBe('Champions')
    expect(tierFromRankPoints(9000)).toBe('Champions')
  })
  it('clamps below the floor and handles missing values', () => {
    expect(tierFromRankPoints(800)).toBe('Copper 5')
    expect(tierFromRankPoints(0)).toBe('Copper 5')
    expect(tierFromRankPoints(null)).toBe('Unranked')
    expect(tierFromRankPoints(undefined)).toBe('Unranked')
  })
})
```

- [ ] **Step 2: Run to verify failure**

Run: `npm run test -- rankTiers` → FAIL (module not found).

- [ ] **Step 3: Implement**

```js
// src/rankTiers.js
// Ranked 2.0 ladder: 100-RP divisions from Copper 5 at 1,000; Champions >= 4,500.
const TIERS = ['Copper', 'Bronze', 'Silver', 'Gold', 'Platinum', 'Emerald', 'Diamond']

export function tierFromRankPoints(rankPoints) {
  if (rankPoints === null || rankPoints === undefined) return 'Unranked'
  if (rankPoints >= 4500) return 'Champions'
  const division = Math.max(0, Math.floor((rankPoints - 1000) / 100))
  const tier = TIERS[Math.floor(division / 5)]
  const sub = 5 - (division % 5)
  return `${tier} ${sub}`
}
```

- [ ] **Step 4: Run to verify pass**

Run: `npm run test -- rankTiers` → PASS.

- [ ] **Step 5: Commit**

```bash
git add src/rankTiers.js src/rankTiers.test.js
git commit -m "feat(viz): RP-to-tier mapping for the rank card"
```

---

### Task 3: Shared formatters (`vizFormat.js`)

**Files:**
- Create: `siege_coach_frontend/src/vizFormat.js`
- Test: `siege_coach_frontend/src/vizFormat.test.js`
- Modify: `siege_coach_frontend/src/vizspec.js` (import `prettyLabel` from the new module, delete the local copy)

**Interfaces:**
- Produces: `prettyLabel(key) -> string` (`'kd_ratio' → 'KD RATIO'`), `fmtNumber(n) -> string` (`3041 → '3,041'`, null/undefined → `'—'`), `kdRatio(kills, deaths) -> number` (2 decimals; `deaths === 0` → kills as-is).

- [ ] **Step 1: Write the failing tests**

```js
// src/vizFormat.test.js
import { describe, it, expect } from 'vitest'
import { prettyLabel, fmtNumber, kdRatio } from './vizFormat.js'

describe('vizFormat', () => {
  it('prettyLabel uppercases and de-underscores', () => {
    expect(prettyLabel('kd_ratio')).toBe('KD RATIO')
    expect(prettyLabel('rank_points')).toBe('RANK POINTS')
  })
  it('fmtNumber adds thousands separators and dashes nulls', () => {
    expect(fmtNumber(3041)).toBe('3,041')
    expect(fmtNumber(0)).toBe('0')
    expect(fmtNumber(1.05)).toBe('1.05')
    expect(fmtNumber(null)).toBe('—')
    expect(fmtNumber(undefined)).toBe('—')
  })
  it('kdRatio divides to 2 decimals, deaths=0 returns kills', () => {
    expect(kdRatio(130, 124)).toBe(1.05)
    expect(kdRatio(3, 0)).toBe(3)
    expect(kdRatio(0, 0)).toBe(0)
  })
})
```

- [ ] **Step 2: Run to verify failure**

Run: `npm run test -- vizFormat` → FAIL (module not found).

- [ ] **Step 3: Implement**

```js
// src/vizFormat.js
export function prettyLabel(key) {
  return key.replaceAll('_', ' ').toUpperCase()
}

export function fmtNumber(n) {
  if (n === null || n === undefined) return '—'
  return n.toLocaleString('en-US')
}

export function kdRatio(kills, deaths) {
  const k = kills ?? 0
  if (!deaths) return k
  return Math.round((k / deaths) * 100) / 100
}
```

- [ ] **Step 4: Point `vizspec.js` at the shared `prettyLabel`**

In `src/vizspec.js`: delete the local `prettyLabel` function (lines 5–7) and add at the top:
```js
import { prettyLabel } from './vizFormat.js'
```

- [ ] **Step 5: Run the full suite**

Run: `npm run test` → all pass (vizspec tests exercise prettyLabel indirectly via card titles).

- [ ] **Step 6: Commit**

```bash
git add src/vizFormat.js src/vizFormat.test.js src/vizspec.js
git commit -m "feat(viz): shared formatters (prettyLabel, fmtNumber, kdRatio)"
```

---

### Task 4: Tightened fallback heuristic (`fallback.js`)

**Files:**
- Create: `siege_coach_frontend/src/fallback.js`
- Test: `siege_coach_frontend/src/fallback.test.js`
- Modify: `siege_coach_frontend/src/vizspec.js` (replace `rowCards`/`findColumn` with `fallbackCards` import)
- Modify: `siege_coach_frontend/src/vizspec.test.js` (one changed expectation, see Step 6)

**Interfaces:**
- Consumes: `prettyLabel` from `./vizFormat.js`.
- Produces: `fallbackCards(rows) -> [card]` (bars card only on confidence, then a table card; never returns an empty array when rows is non-empty — the table always renders). Also exports `classifyColumn(key) -> 'denied'|'preferred'|'neutral'` for tests.

Rules (spec §Tightened fallback):
- Deny as chart metric AND deprioritize in tables: key matches `/(^|_)id$|^rank$|^season$|_number$/`.
- Prefer as chart metric AND prioritize in tables: key matches `/_pct$|_rate$|_ratio$|^kd$|^kd_|_kd$|^avg_|^total_/`.
- Bars render only when: 2–12 rows, a string-typed label column whose values are all unique, and a non-denied numeric column that varies. Metric choice: first preferred column, else first neutral.
- Table column cap 6: order label-candidates + preferred + neutral first (original order within each class), denied last, then slice.

- [ ] **Step 1: Write the failing tests**

```js
// src/fallback.test.js
import { describe, it, expect } from 'vitest'
import { fallbackCards, classifyColumn } from './fallback.js'

describe('classifyColumn', () => {
  it('denies id-like names', () => {
    for (const k of ['season_id', 'match_id', 'id', 'rank', 'season', 'round_number']) {
      expect(classifyColumn(k)).toBe('denied')
    }
  })
  it('prefers rate-like names', () => {
    for (const k of ['win_pct', 'accuracy_rate', 'kd_ratio', 'kd', 'kd_overall', 'avg_kills', 'total_wins']) {
      expect(classifyColumn(k)).toBe('preferred')
    }
  })
  it('everything else is neutral', () => {
    for (const k of ['kills', 'operator', 'wins']) expect(classifyColumn(k)).toBe('neutral')
  })
})

describe('fallbackCards', () => {
  it('never bars a denied metric — table only', () => {
    const rows = [
      { playlist: 'ranked', season_id: 42, rank: 22 },
      { playlist: 'casual', season_id: 42, rank: 19 },
    ]
    expect(fallbackCards(rows).map((c) => c.kind)).toEqual(['table'])
  })
  it('prefers rate-like metrics over neutral ones', () => {
    const rows = [
      { operator: 'Ace', kills: 100, win_pct: 61 },
      { operator: 'Mute', kills: 220, win_pct: 41 },
    ]
    const bars = fallbackCards(rows).find((c) => c.kind === 'bars')
    expect(bars.title).toBe('WIN PCT')
    expect(bars.rows[0]).toEqual({ label: 'Ace', value: 61, display: '61' })
  })
  it('requires unique labels for bars', () => {
    const rows = [
      { side: 'Attacker', kills: 10 },
      { side: 'Attacker', kills: 12 },
    ]
    expect(fallbackCards(rows).map((c) => c.kind)).toEqual(['table'])
  })
  it('drops denied columns first when truncating to 6', () => {
    const rows = [{
      map_id: 1, season_id: 42, map: 'Border', mode: 'bomb',
      kills: 9, deaths: 7, kd_ratio: 1.29, wins: 3,
    }]
    const table = fallbackCards(rows).find((c) => c.kind === 'table')
    expect(table.columns).toEqual(['MAP', 'MODE', 'KD RATIO', 'KILLS', 'DEATHS', 'WINS'])
  })
  it('keeps null rendering and the 8-row cap', () => {
    const rows = Array.from({ length: 10 }, (_, i) => ({ op: `o${i}`, v: i === 0 ? null : i }))
    const table = fallbackCards(rows).find((c) => c.kind === 'table')
    expect(table.rows).toHaveLength(8)
    expect(table.rows[0][1]).toBe('—')
  })
})
```

- [ ] **Step 2: Run to verify failure**

Run: `npm run test -- fallback` → FAIL (module not found).

- [ ] **Step 3: Implement**

```js
// src/fallback.js
import { prettyLabel } from './vizFormat.js'

const MAX_TABLE_COLS = 6
const MAX_TABLE_ROWS = 8
const DENY = /(^|_)id$|^rank$|^season$|_number$/
const PREFER = /_pct$|_rate$|_ratio$|^kd$|^kd_|_kd$|^avg_|^total_/

export function classifyColumn(key) {
  if (DENY.test(key)) return 'denied'
  if (PREFER.test(key)) return 'preferred'
  return 'neutral'
}

function isNumericColumn(rows, key) {
  return rows.every((r) => typeof r[key] === 'number')
}

function pickBarMetric(rows) {
  const keys = Object.keys(rows[0])
  const varies = (key) => new Set(rows.map((r) => r[key])).size > 1
  const candidates = keys.filter(
    (k) => classifyColumn(k) !== 'denied' && isNumericColumn(rows, k) && varies(k),
  )
  return candidates.find((k) => classifyColumn(k) === 'preferred') ?? candidates[0] ?? null
}

function pickLabelColumn(rows) {
  return Object.keys(rows[0]).find((key) => {
    if (!rows.every((r) => typeof r[key] === 'string')) return false
    return new Set(rows.map((r) => r[key])).size === rows.length
  }) ?? null
}

function orderedColumns(rows) {
  const keys = Object.keys(rows[0])
  // Priority: string (label-ish) columns, then preferred metrics, then neutral,
  // denied last. Stable within each class (original order preserved).
  const rank = (k) => {
    if (rows.every((r) => typeof r[k] === 'string')) return 0
    const c = classifyColumn(k)
    return c === 'preferred' ? 1 : c === 'neutral' ? 2 : 3
  }
  return keys
    .map((k, i) => ({ k, i, r: rank(k) }))
    .sort((a, b) => a.r - b.r || a.i - b.i)
    .map(({ k }) => k)
    .slice(0, MAX_TABLE_COLS)
}

export function fallbackCards(rows) {
  const cards = []

  if (rows.length >= 2 && rows.length <= 12) {
    const labelKey = pickLabelColumn(rows)
    const valueKey = pickBarMetric(rows)
    if (labelKey && valueKey) {
      cards.push({
        kind: 'bars',
        title: prettyLabel(valueKey),
        rows: rows
          .map((r) => ({ label: r[labelKey], value: r[valueKey], display: String(r[valueKey]) }))
          .sort((a, b) => b.value - a.value),
      })
    }
  }

  const columns = orderedColumns(rows)
  cards.push({
    kind: 'table',
    title: 'RESULT DATA',
    columns: columns.map(prettyLabel),
    rows: rows.slice(0, MAX_TABLE_ROWS).map((r) =>
      columns.map((c) => (r[c] === null || r[c] === undefined ? '—' : String(r[c]))),
    ),
  })
  return cards
}
```

- [ ] **Step 4: Run to verify pass**

Run: `npm run test -- fallback` → PASS.

- [ ] **Step 5: Switch `vizspec.js` to the new fallback**

In `src/vizspec.js`: delete `findColumn`, `rowCards`, and the `MAX_TABLE_COLS`/`MAX_TABLE_ROWS` constants; add `import { fallbackCards } from './fallback.js'`; in `answerToVizSpec` replace `cards = rowCards(result.rows)` with `cards = fallbackCards(result.rows)`.

- [ ] **Step 6: Update the one changed vizspec expectation and run all tests**

Table headers are now pretty-labeled. In `src/vizspec.test.js`, no existing assertion checks table column text, so no change should be needed — verify with:

Run: `npm run test` → all pass. If the 'maps label+numeric rows to table plus sorted bars' test fails on bars title, it should not: `win_rate` is preferred and the assertion `bars.title === 'WIN RATE'` still holds.

- [ ] **Step 7: Commit**

```bash
git add src/fallback.js src/fallback.test.js src/vizspec.js src/vizspec.test.js
git commit -m "feat(viz): tightened SQL-fallback heuristic (denylist, table-first, smart truncation)"
```

---

### Task 5: Descriptor engine + simple live shapes

**Files:**
- Create: `siege_coach_frontend/src/descriptors.js`
- Test: `siege_coach_frontend/src/descriptors.test.js`
- Modify: `siege_coach_frontend/src/vizspec.js`

**Interfaces:**
- Consumes: `tierFromRankPoints` from `./rankTiers.js`; `prettyLabel, fmtNumber, kdRatio` from `./vizFormat.js`.
- Produces: `structuredCards(question, result) -> [card] | null` — null when the shape is unknown OR every card was skipped (caller falls through to `fallbackCards`). This task registers `live:stats`, `live:account_info`, `live:playtime`, `live:ban_status`. Later tasks add more keys to the same `DESCRIPTORS` object.

- [ ] **Step 1: Write the failing tests**

```js
// src/descriptors.test.js
import { describe, it, expect } from 'vitest'
import { structuredCards } from './descriptors.js'

const live = (statType, rows) => ({
  source: 'live', rows, error: null, live_meta: { stat_type: statType },
})

describe('structuredCards — dispatch', () => {
  it('returns null for unknown shapes', () => {
    expect(structuredCards('q', { source: 'sql', rows: [{ a: 1 }] })).toBeNull()
    expect(structuredCards('q', live('nonsense', [{ a: 1 }]))).toBeNull()
  })
  it('returns null when required fields are missing (all cards skip)', () => {
    expect(structuredCards('q', live('stats', [{ unexpected: 1 }]))).toBeNull()
  })
})

describe('live:stats', () => {
  const rows = [
    { board: 'ranked', season_id: 41, rank: 20, rank_points: 2900, max_rank_points: 3000, kills: 90, deaths: 100, wins: 10, losses: 12 },
    { board: 'ranked', season_id: 42, rank: 22, rank_points: 3041, max_rank_points: 3175, kills: 130, deaths: 124, wins: 19, losses: 23 },
    { board: 'casual', season_id: 42, rank: 0, rank_points: 1200, max_rank_points: 1300, kills: 50, deaths: 40, wins: 6, losses: 4 },
  ]
  it('emits one rank card per board using the latest season', () => {
    const cards = structuredCards('what is my rank?', live('stats', rows))
    const ranks = cards.filter((c) => c.kind === 'rank')
    expect(ranks).toHaveLength(2)
    expect(ranks[0]).toMatchObject({
      kind: 'rank', title: 'RANKED', tier: 'Platinum 5', points: '3,041 RP',
      sub: 'MAX: PLATINUM 4 · 3,175 RP',
    })
    expect(ranks[1].tier).toBe('Copper 3')
  })
  it('emits a tiles row per board with K/D and W/L tones', () => {
    const cards = structuredCards('rank?', live('stats', rows))
    const tiles = cards.filter((c) => c.kind === 'tiles')
    expect(tiles[0].title).toBe('RANKED')
    expect(tiles[0].tiles).toEqual([
      { label: 'K/D', value: '1.05', tone: undefined },
      { label: 'KILLS', value: '130', tone: undefined },
      { label: 'DEATHS', value: '124', tone: undefined },
      { label: 'WINS', value: '19', tone: 'good' },
      { label: 'LOSSES', value: '23', tone: 'bad' },
    ])
  })
})

describe('live:account_info / playtime / ban_status', () => {
  it('account_info becomes a tiles row', () => {
    const cards = structuredCards('level?', live('account_info', [
      { level: 291, xp: 88000, platforms: ['uplay'] },
    ]))
    expect(cards).toEqual([{
      kind: 'tiles', title: undefined,
      tiles: [
        { label: 'LEVEL', value: '291', tone: undefined },
        { label: 'XP', value: '88,000', tone: undefined },
        { label: 'PLATFORMS', value: 'uplay', tone: undefined },
      ],
    }])
  })
  it('playtime becomes a tiles row', () => {
    const cards = structuredCards('playtime?', live('playtime', [
      { total_hours_played: 412.5, operator_count: 71 },
    ]))
    expect(cards[0].tiles[0]).toEqual({ label: 'HOURS PLAYED', value: '412.5', tone: undefined })
    expect(cards[0].tiles[1]).toEqual({ label: 'OPERATORS PLAYED', value: '71', tone: undefined })
  })
  it('ban_status becomes a status tile with tone', () => {
    const clean = structuredCards('banned?', live('ban_status', [
      { is_banned: false, ban_count: 0, reasons: [], most_recent_ban_date: null },
    ]))
    expect(clean[0].tiles[0]).toEqual({ label: 'STATUS', value: 'CLEAN', tone: 'good' })
    const banned = structuredCards('banned?', live('ban_status', [
      { is_banned: true, ban_count: 2, reasons: ['Cheating'], most_recent_ban_date: '2025-01-01' },
    ]))
    expect(banned[0].tiles[0]).toEqual({ label: 'STATUS', value: 'BANNED', tone: 'bad' })
    expect(banned[0].tiles[1]).toEqual({ label: 'BANS', value: '2', tone: undefined })
  })
})
```

- [ ] **Step 2: Run to verify failure**

Run: `npm run test -- descriptors` → FAIL (module not found).

- [ ] **Step 3: Implement**

```js
// src/descriptors.js
import { tierFromRankPoints } from './rankTiers.js'
import { fmtNumber, kdRatio } from './vizFormat.js'

// Helper: build a tile, or null when the row lacks the field (nulls are filtered out
// by the caller so a missing field shrinks the row instead of rendering a dash tile).
function tile(label, value, tone) {
  if (value === null || value === undefined) return null
  return { label, value: String(value), tone }
}

function tilesCard(title, tiles) {
  const present = tiles.filter(Boolean)
  return present.length ? { kind: 'tiles', title, tiles: present } : null
}

function statsCards(question, result) {
  const byBoard = new Map()
  for (const row of result.rows) {
    if (row.board === undefined || row.rank_points === undefined) continue
    const seen = byBoard.get(row.board)
    if (!seen || (row.season_id ?? 0) > (seen.season_id ?? 0)) byBoard.set(row.board, row)
  }
  const cards = []
  for (const [board, r] of byBoard) {
    const title = String(board).toUpperCase()
    const maxTier = r.max_rank_points != null ? tierFromRankPoints(r.max_rank_points) : null
    cards.push({
      kind: 'rank',
      title,
      tier: tierFromRankPoints(r.rank_points),
      points: `${fmtNumber(r.rank_points)} RP`,
      sub: maxTier ? `MAX: ${maxTier.toUpperCase()} · ${fmtNumber(r.max_rank_points)} RP` : undefined,
    })
    cards.push(tilesCard(title, [
      r.kills != null && r.deaths != null ? tile('K/D', kdRatio(r.kills, r.deaths).toFixed(2)) : null,
      tile('KILLS', fmtNumber(r.kills)),
      tile('DEATHS', fmtNumber(r.deaths)),
      tile('WINS', r.wins != null ? fmtNumber(r.wins) : null, 'good'),
      tile('LOSSES', r.losses != null ? fmtNumber(r.losses) : null, 'bad'),
    ]))
  }
  return cards
}

function accountInfoCards(question, result) {
  const r = result.rows[0] ?? {}
  return [tilesCard(undefined, [
    tile('LEVEL', fmtNumber(r.level)),
    tile('XP', fmtNumber(r.xp)),
    Array.isArray(r.platforms) && r.platforms.length
      ? tile('PLATFORMS', r.platforms.join(', '))
      : null,
  ])]
}

function playtimeCards(question, result) {
  const r = result.rows[0] ?? {}
  return [tilesCard(undefined, [
    tile('HOURS PLAYED', fmtNumber(r.total_hours_played)),
    tile('OPERATORS PLAYED', fmtNumber(r.operator_count)),
  ])]
}

function banStatusCards(question, result) {
  const r = result.rows[0] ?? {}
  if (r.is_banned === undefined) return [null]
  return [tilesCard(undefined, [
    tile('STATUS', r.is_banned ? 'BANNED' : 'CLEAN', r.is_banned ? 'bad' : 'good'),
    r.ban_count ? tile('BANS', fmtNumber(r.ban_count)) : null,
    r.most_recent_ban_date ? tile('LAST BAN', r.most_recent_ban_date) : null,
  ])]
}

const DESCRIPTORS = {
  'live:stats': statsCards,
  'live:account_info': accountInfoCards,
  'live:playtime': playtimeCards,
  'live:ban_status': banStatusCards,
}

export function structuredCards(question, result) {
  const key = result.source === 'live'
    ? `live:${result.live_meta?.stat_type}`
    : result.source
  const builder = DESCRIPTORS[key]
  if (!builder) return null
  const cards = builder(question, result).filter(Boolean)
  return cards.length ? cards : null
}

export { DESCRIPTORS }
```

- [ ] **Step 4: Run to verify pass**

Run: `npm run test -- descriptors` → PASS.

- [ ] **Step 5: Wire the dispatcher into `vizspec.js`**

Replace the body of `answerToVizSpec` in `src/vizspec.js` with:

```js
export function answerToVizSpec(question, result) {
  if (result.error || result.source === 'out_of_scope') return null

  let cards = null
  if (result.scores) {
    cards = evaluationCards(result.scores)
  } else {
    cards = structuredCards(question, result)
    if (!cards && Array.isArray(result.rows) && result.rows.length > 0) {
      cards = fallbackCards(result.rows)
    }
  }
  if (!cards || cards.length === 0) return null

  let q = question.toUpperCase()
  if (q.length > MAX_TITLE) q = `${q.slice(0, MAX_TITLE - 1)}…`
  return { title: `VISUALS — “${q}”`, cards }
}
```
and add `import { structuredCards } from './descriptors.js'` at the top.

- [ ] **Step 6: Run the full suite**

Run: `npm run test` → all pass (existing vizspec tests use `source: 'sql'`, which `structuredCards` returns null for, so they still hit the fallback).

- [ ] **Step 7: Commit**

```bash
git add src/descriptors.js src/descriptors.test.js src/vizspec.js
git commit -m "feat(viz): descriptor engine with stats/account/playtime/ban shapes"
```

---

### Task 6: operator_stats (question-aware metrics) + season_history descriptors

**Files:**
- Modify: `siege_coach_frontend/src/descriptors.js`
- Test: `siege_coach_frontend/src/descriptors.test.js` (append)

**Interfaces:**
- Consumes: `DESCRIPTORS`, `tile`, `tilesCard` from Task 5 (same file); `prettyLabel` from `./vizFormat.js`.
- Produces: `matchMetrics(question) -> ['kd'] | ['win_percent'] | ['kd', 'win_percent']` (exported for tests); `DESCRIPTORS['live:operator_stats']` and `DESCRIPTORS['live:season_history']` registered.

- [ ] **Step 1: Write the failing tests (append to `descriptors.test.js`)**

```js
import { matchMetrics } from './descriptors.js'

describe('matchMetrics', () => {
  it('K/D phrasings pick kd only', () => {
    for (const q of ['what is my k/d?', 'my KD by operator', 'most kills op']) {
      expect(matchMetrics(q)).toEqual(['kd'])
    }
  })
  it('win phrasings pick win_percent only', () => {
    for (const q of ['best win rate operator', 'winrate per op', 'which op wins most']) {
      expect(matchMetrics(q)).toEqual(['win_percent'])
    }
  })
  it('both or neither picks both', () => {
    expect(matchMetrics('kd and win rate per op')).toEqual(['kd', 'win_percent'])
    expect(matchMetrics('who is my best operator?')).toEqual(['kd', 'win_percent'])
  })
})

describe('live:operator_stats', () => {
  const rows = [
    { operator: 'Osa', side: 'Attacker', kd: 1.06, win_percent: 50.0, headshot_percent: 29.4, kills: 17, deaths: 16, matches_played: 24 },
    { operator: 'Kaid', side: 'Defender', kd: 1.5, win_percent: 73.7, headshot_percent: 46.7, kills: 15, deaths: 10, matches_played: 19 },
    { operator: 'Twitch', side: 'Attacker', kd: 0.62, win_percent: 56.3, headshot_percent: 0.0, kills: 8, deaths: 13, matches_played: 16 },
  ]
  const result = { source: 'live', rows, error: null, live_meta: { stat_type: 'operator_stats' } }

  it('kd question → one K/D bars card sorted desc, plus table', () => {
    const cards = structuredCards('kd by operator?', result)
    const bars = cards.filter((c) => c.kind === 'bars')
    expect(bars).toHaveLength(1)
    expect(bars[0].title).toBe('K/D')
    expect(bars[0].rows[0]).toEqual({ label: 'Kaid', value: 1.5, display: '1.5' })
    expect(cards.at(-1).kind).toBe('table')
  })
  it('ambiguous question → both bars cards', () => {
    const cards = structuredCards('best operator?', result)
    expect(cards.filter((c) => c.kind === 'bars').map((c) => c.title)).toEqual(['K/D', 'WIN RATE'])
  })
  it('caps bars at top 10 by metric', () => {
    const many = Array.from({ length: 30 }, (_, i) => ({
      operator: `Op${i}`, side: 'Attacker', kd: i / 10, win_percent: 50,
      headshot_percent: 10, kills: i, deaths: 10, matches_played: 5,
    }))
    const cards = structuredCards('kd?', { ...result, rows: many })
    expect(cards.find((c) => c.kind === 'bars').rows).toHaveLength(10)
  })
})

describe('live:season_history', () => {
  const rows = [
    { season: 30, season_name: 'Daybreak', playlist: 'ranked', matches_played: 91, matches_won: 54, matches_lost: 37, kd_ratio: 1.21, rank_points: 3600, max_rank_points: 3903 },
    { season: 29, season_name: 'Prep Phase', playlist: 'ranked', matches_played: 13, matches_won: 6, matches_lost: 7, kd_ratio: 1.02, rank_points: 1500, max_rank_points: 1625 },
  ]
  const result = { source: 'live', rows, error: null, live_meta: { stat_type: 'season_history' } }

  it('emits a line card sorted by season ascending, plus table', () => {
    const cards = structuredCards('am I improving?', result)
    const line = cards.find((c) => c.kind === 'line')
    expect(line.x).toEqual(['Prep Phase', 'Daybreak'])
    expect(line.series).toEqual([
      { name: 'K/D', values: [1.02, 1.21] },
      { name: 'RP', values: [1500, 3600] },
    ])
    const table = cards.find((c) => c.kind === 'table')
    expect(table.columns).toEqual(['SEASON NAME', 'PLAYLIST', 'KD RATIO', 'RANK POINTS', 'MATCHES WON', 'MATCHES LOST'])
  })
})
```

- [ ] **Step 2: Run to verify failure**

Run: `npm run test -- descriptors` → FAIL (`matchMetrics` not exported).

- [ ] **Step 3: Implement (append to `descriptors.js`, register in `DESCRIPTORS`)**

```js
import { prettyLabel } from './vizFormat.js'  // add to the existing import block

const MAX_BAR_ROWS = 10
const METRIC_TITLES = { kd: 'K/D', win_percent: 'WIN RATE' }

export function matchMetrics(question) {
  const q = question.toLowerCase()
  const wantsKd = /\bk\/?d\b|kill/.test(q)
  const wantsWr = /win\s?-?rate|win\s?%|win\s?percent|\bwins?\b/.test(q)
  if (wantsKd && !wantsWr) return ['kd']
  if (wantsWr && !wantsKd) return ['win_percent']
  return ['kd', 'win_percent']
}

function descriptorTable(rows, columns) {
  const present = columns.filter((c) => rows.some((r) => r[c] !== undefined))
  if (!present.length) return null
  return {
    kind: 'table',
    title: 'DETAILS',
    columns: present.map(prettyLabel),
    rows: rows.slice(0, 8).map((r) =>
      present.map((c) => (r[c] === null || r[c] === undefined ? '—' : String(r[c]))),
    ),
  }
}

function operatorStatsCards(question, result) {
  const rows = result.rows.filter((r) => r.operator !== undefined)
  if (!rows.length) return [null]
  const cards = []
  for (const metric of matchMetrics(question)) {
    const withMetric = rows.filter((r) => typeof r[metric] === 'number')
    if (withMetric.length < 2) continue
    if (new Set(withMetric.map((r) => r[metric])).size < 2) continue
    cards.push({
      kind: 'bars',
      title: METRIC_TITLES[metric],
      rows: withMetric
        .map((r) => ({ label: r.operator, value: r[metric], display: String(r[metric]) }))
        .sort((a, b) => b.value - a.value)
        .slice(0, MAX_BAR_ROWS),
    })
  }
  cards.push(descriptorTable(rows, [
    'operator', 'side', 'kd', 'win_percent', 'headshot_percent', 'matches_played',
  ]))
  return cards
}

function seasonHistoryCards(question, result) {
  const rows = result.rows
    .filter((r) => r.season !== undefined)
    .sort((a, b) => a.season - b.season)
  if (!rows.length) return [null]
  const cards = []
  const kd = rows.map((r) => r.kd_ratio ?? null)
  const rp = rows.map((r) => r.rank_points ?? null)
  if (rows.length >= 2 && (kd.some((v) => v !== null) || rp.some((v) => v !== null))) {
    const series = []
    if (kd.some((v) => v !== null)) series.push({ name: 'K/D', values: kd })
    if (rp.some((v) => v !== null)) series.push({ name: 'RP', values: rp })
    cards.push({
      kind: 'line',
      title: 'SEASON TREND',
      x: rows.map((r) => r.season_name ?? `S${r.season}`),
      series,
    })
  }
  cards.push(descriptorTable(rows, [
    'season_name', 'playlist', 'kd_ratio', 'rank_points', 'matches_won', 'matches_lost',
  ]))
  return cards
}

// add to the DESCRIPTORS object literal:
//   'live:operator_stats': operatorStatsCards,
//   'live:season_history': seasonHistoryCards,
```

- [ ] **Step 4: Run to verify pass**

Run: `npm run test` → all pass.

- [ ] **Step 5: Commit**

```bash
git add src/descriptors.js src/descriptors.test.js
git commit -m "feat(viz): operator_stats (question-aware metrics) + season_history descriptors"
```

---

### Task 7: Replay shapes (match_history + match_detail)

**Files:**
- Modify: `siege_coach_frontend/src/descriptors.js`
- Test: `siege_coach_frontend/src/descriptors.test.js` (append)

**Interfaces:**
- Consumes: `tile`, `tilesCard`, `descriptorTable`, `DESCRIPTORS` from Tasks 5–6.
- Produces: `DESCRIPTORS['replay_match_history']` and `DESCRIPTORS['replay_match_detail']` registered. match_detail reads `result.match_detail`, not `result.rows`.

- [ ] **Step 1: Write the failing tests (append to `descriptors.test.js`)**

```js
describe('replay_match_history', () => {
  const rows = [
    { match_id: 'a', played_at: '2026-07-11', map: 'Border', mode: 'QuickMatchBomb', blue_score: 3, orange_score: 0, rounds_played: 3, kills: 1, deaths: 1, shots_fired: 28, shots_hit: 1, shot_accuracy_pct: 3.6 },
    { match_id: 'b', played_at: '2026-07-10', map: 'Chalet', mode: 'QuickMatchBomb', blue_score: 2, orange_score: 3, rounds_played: 5, kills: 6, deaths: 4, shots_fired: 60, shots_hit: 12, shot_accuracy_pct: 20.0 },
  ]
  const result = { source: 'replay_match_history', rows, error: null }

  it('emits a summary tiles strip and a match table with a score column', () => {
    const cards = structuredCards('last 2 matches?', result)
    const tiles = cards.find((c) => c.kind === 'tiles')
    expect(tiles.tiles).toEqual([
      { label: 'MATCHES', value: '2', tone: undefined },
      { label: 'KILLS', value: '7', tone: undefined },
      { label: 'DEATHS', value: '5', tone: undefined },
      { label: 'K/D', value: '1.40', tone: undefined },
    ])
    const table = cards.find((c) => c.kind === 'table')
    expect(table.columns).toEqual(['MAP', 'MODE', 'SCORE', 'KILLS', 'DEATHS', 'ACCURACY'])
    expect(table.rows[0]).toEqual(['Border', 'QuickMatchBomb', '3–0', '1', '1', '3.6%'])
  })
})

describe('replay_match_detail', () => {
  const detail = {
    match_id: 'a', played_at: '2026-07-11', map: 'Border', mode: 'QuickMatchBomb',
    blue_score: 3, orange_score: 0,
    rounds: [
      { round_number: 0, side: 'Attacker', operator: 'Osa', primary_weapon: 'Mk 14 EBR', secondary_weapon: 'RG15', kills: 1, deaths: 1, shots_fired: 28, shots_hit: 1, shot_accuracy_pct: 3.6, headshots: 1, headshot_pct: 100.0, is_clutch: false },
      { round_number: 1, side: 'Defender', operator: 'Azami', primary_weapon: 'ACS12', secondary_weapon: 'D-50', kills: 0, deaths: 0, shots_fired: 0, shots_hit: 0, shot_accuracy_pct: 0.0, headshots: 0, headshot_pct: 0.0, is_clutch: false },
      { round_number: 2, side: 'Defender', operator: 'Lesion', primary_weapon: 'T-5 SMG', secondary_weapon: 'Q-929', kills: 0, deaths: 0, shots_fired: 0, shots_hit: 0, shot_accuracy_pct: 0.0, headshots: 0, headshot_pct: 0.0, is_clutch: false },
    ],
    engagements: [
      { round_number: 0, player_a: 'GreasyJam', player_b: 'WonderWaffles16', first_shooter: 'GreasyJam', winner: 'GreasyJam', outcome: 'shooter_won_no_return_fire', is_trade: false },
      { round_number: 0, player_a: 'xXnice_NinjaXx', player_b: 'GreasyJam', first_shooter: 'xXnice_NinjaXx', winner: 'xXnice_NinjaXx', outcome: 'shooter_won_after_return_fire', is_trade: false },
    ],
    play_by_play: ['GreasyJam eliminated WonderWaffles16', 'xXnice_NinjaXx eliminated GreasyJam'],
  }
  const result = { source: 'replay_match_detail', rows: [], match_detail: detail, error: null }

  it('emits headline tiles without a W/L claim', () => {
    const cards = structuredCards('how did I do?', result)
    const headline = cards[0]
    expect(headline.kind).toBe('tiles')
    expect(headline.title).toBe('BORDER · QUICKMATCHBOMB')
    expect(headline.tiles).toEqual([
      { label: 'FINAL', value: '3–0', tone: undefined },
      { label: 'K/D', value: '1/1', tone: undefined },
      { label: 'ACCURACY', value: '3.6%', tone: undefined },
      { label: 'CLUTCHES', value: '0', tone: undefined },
    ])
  })
  it('emits grouped per-round kills-vs-deaths bars with 1-based labels', () => {
    const cards = structuredCards('how did I do?', result)
    const bars = cards.find((c) => c.kind === 'bars')
    expect(bars.x).toEqual(['R1', 'R2', 'R3'])
    expect(bars.series).toEqual([
      { name: 'Kills', values: [1, 0, 0] },
      { name: 'Deaths', values: [1, 0, 0] },
    ])
  })
  it('emits engagement-outcome tiles', () => {
    const cards = structuredCards('how did I do?', result)
    const outcomes = cards.filter((c) => c.kind === 'tiles')[1]
    expect(outcomes.title).toBe('ENGAGEMENT OUTCOMES')
    expect(outcomes.tiles).toEqual([
      { label: 'SHOOTER WON NO RETURN FIRE', value: '1', tone: undefined },
      { label: 'SHOOTER WON AFTER RETURN FIRE', value: '1', tone: undefined },
    ])
  })
  it('emits a 1-based round-detail table', () => {
    const cards = structuredCards('how did I do?', result)
    const table = cards.find((c) => c.kind === 'table')
    expect(table.columns).toEqual(['ROUND', 'SIDE', 'OPERATOR', 'WEAPON', 'K/D', 'HS%', 'ACC%', 'CLUTCH'])
    expect(table.rows[0]).toEqual(['R1', 'ATK', 'Osa', 'Mk 14 EBR', '1/1', '100%', '3.6%', '—'])
    expect(table.rows[1]).toEqual(['R2', 'DEF', 'Azami', 'ACS12', '0/0', '0%', '0%', '—'])
  })
  it('emits a flat play-by-play feed', () => {
    const cards = structuredCards('how did I do?', result)
    const feed = cards.find((c) => c.kind === 'feed')
    expect(feed.title).toBe('PLAY-BY-PLAY')
    expect(feed.items).toEqual(detail.play_by_play)
  })
  it('skips the feed card when play_by_play is empty, keeps the rest', () => {
    const bare = { ...detail, play_by_play: [] }
    const cards = structuredCards('q', { ...result, match_detail: bare })
    expect(cards.find((c) => c.kind === 'feed')).toBeUndefined()
    expect(cards.find((c) => c.kind === 'table')).toBeDefined()
  })
})
```

- [ ] **Step 2: Run to verify failure**

Run: `npm run test -- descriptors` → FAIL (unknown shapes return null).

- [ ] **Step 3: Implement (append to `descriptors.js`, register both keys)**

```js
function matchHistoryCards(question, result) {
  const rows = result.rows.filter((r) => r.map !== undefined)
  if (!rows.length) return [null]
  const kills = rows.reduce((s, r) => s + (r.kills ?? 0), 0)
  const deaths = rows.reduce((s, r) => s + (r.deaths ?? 0), 0)
  const cards = [tilesCard(undefined, [
    tile('MATCHES', fmtNumber(rows.length)),
    tile('KILLS', fmtNumber(kills)),
    tile('DEATHS', fmtNumber(deaths)),
    tile('K/D', kdRatio(kills, deaths).toFixed(2)),
  ])]
  cards.push({
    kind: 'table',
    title: 'MATCHES',
    columns: ['MAP', 'MODE', 'SCORE', 'KILLS', 'DEATHS', 'ACCURACY'],
    rows: rows.slice(0, 8).map((r) => [
      String(r.map ?? '—'),
      String(r.mode ?? '—'),
      `${r.blue_score ?? '—'}–${r.orange_score ?? '—'}`,
      String(r.kills ?? '—'),
      String(r.deaths ?? '—'),
      r.shot_accuracy_pct != null ? `${r.shot_accuracy_pct}%` : '—',
    ]),
  })
  return cards
}

function matchDetailCards(question, result) {
  const d = result.match_detail
  if (!d || !Array.isArray(d.rounds) || !d.rounds.length) return [null]
  const rounds = d.rounds
  const kills = rounds.reduce((s, r) => s + (r.kills ?? 0), 0)
  const deaths = rounds.reduce((s, r) => s + (r.deaths ?? 0), 0)
  const fired = rounds.reduce((s, r) => s + (r.shots_fired ?? 0), 0)
  const hit = rounds.reduce((s, r) => s + (r.shots_hit ?? 0), 0)
  const clutches = rounds.filter((r) => r.is_clutch).length
  const accuracy = fired > 0 ? Math.round((hit / fired) * 1000) / 10 : 0

  const cards = [
    tilesCard(`${String(d.map ?? '').toUpperCase()} · ${String(d.mode ?? '').toUpperCase()}`, [
      tile('FINAL', `${d.blue_score ?? '—'}–${d.orange_score ?? '—'}`),
      tile('K/D', `${kills}/${deaths}`),
      tile('ACCURACY', `${accuracy}%`),
      tile('CLUTCHES', fmtNumber(clutches)),
    ]),
    {
      kind: 'bars',
      title: 'KILLS VS DEATHS BY ROUND',
      x: rounds.map((r) => `R${r.round_number + 1}`),
      series: [
        { name: 'Kills', values: rounds.map((r) => r.kills ?? 0) },
        { name: 'Deaths', values: rounds.map((r) => r.deaths ?? 0) },
      ],
    },
  ]

  if (Array.isArray(d.engagements) && d.engagements.length) {
    const counts = new Map()
    for (const e of d.engagements) {
      if (!e.outcome) continue
      counts.set(e.outcome, (counts.get(e.outcome) ?? 0) + 1)
    }
    cards.push(tilesCard('ENGAGEMENT OUTCOMES',
      [...counts].map(([outcome, n]) => tile(prettyLabel(outcome), fmtNumber(n)))))
  }

  cards.push({
    kind: 'table',
    title: 'ROUND DETAIL',
    columns: ['ROUND', 'SIDE', 'OPERATOR', 'WEAPON', 'K/D', 'HS%', 'ACC%', 'CLUTCH'],
    rows: rounds.map((r) => [
      `R${r.round_number + 1}`,
      r.side === 'Attacker' ? 'ATK' : 'DEF',
      String(r.operator ?? '—'),
      String(r.primary_weapon ?? '—'),
      `${r.kills ?? 0}/${r.deaths ?? 0}`,
      r.headshot_pct != null ? `${Math.round(r.headshot_pct)}%` : '—',
      r.shot_accuracy_pct != null ? `${r.shot_accuracy_pct}%` : '—',
      r.is_clutch ? '✓' : '—',
    ]),
  })

  if (Array.isArray(d.play_by_play) && d.play_by_play.length) {
    cards.push({ kind: 'feed', title: 'PLAY-BY-PLAY', items: d.play_by_play })
  }
  return cards
}

// add to the DESCRIPTORS object literal:
//   'replay_match_history': matchHistoryCards,
//   'replay_match_detail': matchDetailCards,
```

Note the round-detail table has 8 columns — that is fine: the 6-column cap belongs to the *fallback* path only; descriptor tables declare their own columns.

- [ ] **Step 4: Run to verify pass**

Run: `npm run test` → all pass.

- [ ] **Step 5: Commit**

```bash
git add src/descriptors.js src/descriptors.test.js
git commit -m "feat(viz): replay match_history + 5-card match_detail descriptors"
```

---

### Task 8: Drop the redundant gauges card from evaluation

**Files:**
- Modify: `siege_coach_frontend/src/vizspec.js`
- Modify: `siege_coach_frontend/src/vizspec.test.js`

**Interfaces:**
- Consumes/produces: `evaluationCards(scores)` stays in `vizspec.js`, now returns radar card(s) only.

- [ ] **Step 1: Update the test** — in `vizspec.test.js`, replace the `'maps a single evaluation to radar + gauges'` test with:

```js
  it('maps a single evaluation to a radar card only', () => {
    const spec = answerToVizSpec('rate my Ace', {
      scores: flatScore, explanation: 'x', error: null, source: 'live' })
    expect(spec.cards).toHaveLength(1)
    expect(spec.cards[0]).toMatchObject({
      kind: 'radar', title: 'IMPACT SCORE — ACE', total: 72.5 })
    expect(spec.cards[0].axes[0]).toEqual({ label: 'WIN RATE', value: 61.0 })
  })
```

- [ ] **Step 2: Run to verify failure**

Run: `npm run test -- vizspec` → FAIL (2 cards returned).

- [ ] **Step 3: Implement** — in `vizspec.js`, change the single-score branch of `evaluationCards` from

```js
  if (scores.components) {
    const radar = radarCard(scores, `IMPACT SCORE — ${scores.operator.toUpperCase()}`)
    return [radar, { kind: 'gauges', tiles: radar.axes.map((a) => ({ ...a })) }]
  }
```
to
```js
  if (scores.components) {
    return [radarCard(scores, `IMPACT SCORE — ${scores.operator.toUpperCase()}`)]
  }
```

- [ ] **Step 4: Run to verify pass**

Run: `npm run test` → all pass.

- [ ] **Step 5: Commit**

```bash
git add src/vizspec.js src/vizspec.test.js
git commit -m "feat(viz): drop redundant gauges card from evaluation view"
```

---

### Task 9: Pure ECharts option builders (`echartsOptions.js`)

**Files:**
- Create: `siege_coach_frontend/src/echartsOptions.js`
- Test: `siege_coach_frontend/src/echartsOptions.test.js`

**Interfaces:**
- Consumes: the card shapes from the contracts section.
- Produces: `buildOption(card, palette) -> object` where `palette = { text, textDim, border, accent, chart2, good, bad, panel }` (plain hex strings). Handles `card.kind` of `radar`, `bars` (both variants), `line`. Task 10's `EChart.jsx` calls this.

- [ ] **Step 1: Write the failing tests**

```js
// src/echartsOptions.test.js
import { describe, it, expect } from 'vitest'
import { buildOption } from './echartsOptions.js'

const palette = {
  text: '#e8eaed', textDim: '#9aa3ad', border: '#2a3038', accent: '#f2a33c',
  chart2: '#5b8db8', good: '#46a758', bad: '#e5484d', panel: '#1b1f24',
}

describe('buildOption', () => {
  it('radar: one axis per component, value series, max 100', () => {
    const opt = buildOption({
      kind: 'radar', title: 'X', total: 72,
      axes: [{ label: 'WIN RATE', value: 61 }, { label: 'KD', value: 70 }],
    }, palette)
    expect(opt.radar.indicator).toEqual([
      { name: 'WIN RATE', max: 100 }, { name: 'KD', max: 100 },
    ])
    expect(opt.series[0].data[0].value).toEqual([61, 70])
    expect(opt.tooltip).toBeDefined()
  })

  it('bars rows-variant: horizontal, category y-axis reversed so #1 is on top', () => {
    const opt = buildOption({
      kind: 'bars', title: 'K/D',
      rows: [{ label: 'Kaid', value: 1.5, display: '1.5' }, { label: 'Osa', value: 1.06, display: '1.06' }],
    }, palette)
    expect(opt.yAxis.type).toBe('category')
    expect(opt.yAxis.data).toEqual(['Kaid', 'Osa'])
    expect(opt.yAxis.inverse).toBe(true)
    expect(opt.series[0].data).toEqual([1.5, 1.06])
  })

  it('bars grouped-variant: vertical, one series per name, kills green deaths red', () => {
    const opt = buildOption({
      kind: 'bars', title: 'KILLS VS DEATHS BY ROUND',
      x: ['R1', 'R2'], series: [
        { name: 'Kills', values: [1, 0] }, { name: 'Deaths', values: [1, 0] },
      ],
    }, palette)
    expect(opt.xAxis.data).toEqual(['R1', 'R2'])
    expect(opt.series.map((s) => s.name)).toEqual(['Kills', 'Deaths'])
    expect(opt.series[0].itemStyle.color).toBe(palette.good)
    expect(opt.series[1].itemStyle.color).toBe(palette.bad)
  })

  it('line: one y-axis per series (dual-axis for K/D vs RP scales)', () => {
    const opt = buildOption({
      kind: 'line', title: 'SEASON TREND',
      x: ['S1', 'S2'], series: [
        { name: 'K/D', values: [1.0, 1.2] }, { name: 'RP', values: [1500, 3600] },
      ],
    }, palette)
    expect(opt.yAxis).toHaveLength(2)
    expect(opt.series[0].yAxisIndex).toBe(0)
    expect(opt.series[1].yAxisIndex).toBe(1)
    expect(opt.series.every((s) => s.type === 'line')).toBe(true)
  })
})
```

- [ ] **Step 2: Run to verify failure**

Run: `npm run test -- echartsOptions` → FAIL (module not found).

- [ ] **Step 3: Implement**

```js
// src/echartsOptions.js
// Pure option builders -- no echarts import, no DOM. EChart.jsx supplies the palette
// from CSS custom properties at render time so options follow the active theme.

const GROUP_COLORS = { Kills: 'good', Deaths: 'bad' }

function axisText(palette) {
  return { color: palette.textDim, fontFamily: 'JetBrains Mono, monospace', fontSize: 11 }
}

function baseGrid(palette) {
  return {
    tooltip: { trigger: 'axis', backgroundColor: palette.panel,
      borderColor: palette.border, textStyle: { color: palette.text } },
    grid: { left: 8, right: 8, top: 24, bottom: 4, containLabel: true },
  }
}

function radarOption(card, palette) {
  return {
    tooltip: { backgroundColor: palette.panel, borderColor: palette.border,
      textStyle: { color: palette.text } },
    radar: {
      indicator: card.axes.map((a) => ({ name: a.label, max: 100 })),
      axisName: axisText(palette),
      splitLine: { lineStyle: { color: palette.border } },
      splitArea: { show: false },
      axisLine: { lineStyle: { color: palette.border } },
    },
    series: [{
      type: 'radar',
      data: [{
        value: card.axes.map((a) => a.value),
        name: card.title,
        areaStyle: { color: palette.accent, opacity: 0.25 },
        lineStyle: { color: palette.accent },
        itemStyle: { color: palette.accent },
      }],
    }],
  }
}

function barsRowsOption(card, palette) {
  return {
    ...baseGrid(palette),
    xAxis: { type: 'value', axisLabel: axisText(palette),
      splitLine: { lineStyle: { color: palette.border } } },
    yAxis: { type: 'category', data: card.rows.map((r) => r.label),
      inverse: true, axisLabel: axisText(palette) },
    series: [{
      type: 'bar',
      data: card.rows.map((r) => r.value),
      itemStyle: { color: palette.accent },
      label: { show: true, position: 'right', color: palette.text,
        formatter: ({ dataIndex }) => card.rows[dataIndex].display },
    }],
  }
}

function barsGroupedOption(card, palette) {
  return {
    ...baseGrid(palette),
    legend: { textStyle: axisText(palette), top: 0 },
    xAxis: { type: 'category', data: card.x, axisLabel: axisText(palette) },
    yAxis: { type: 'value', axisLabel: axisText(palette), minInterval: 1,
      splitLine: { lineStyle: { color: palette.border } } },
    series: card.series.map((s, i) => ({
      type: 'bar',
      name: s.name,
      data: s.values,
      itemStyle: { color: palette[GROUP_COLORS[s.name]] ?? (i === 0 ? palette.accent : palette.chart2) },
    })),
  }
}

function lineOption(card, palette) {
  const colors = [palette.accent, palette.chart2]
  return {
    ...baseGrid(palette),
    legend: { textStyle: axisText(palette), top: 0 },
    xAxis: { type: 'category', data: card.x, axisLabel: axisText(palette) },
    yAxis: card.series.map((s, i) => ({
      type: 'value', axisLabel: axisText(palette), scale: true,
      splitLine: i === 0 ? { lineStyle: { color: palette.border } } : { show: false },
    })),
    series: card.series.map((s, i) => ({
      type: 'line',
      name: s.name,
      yAxisIndex: i,
      data: s.values,
      symbol: 'circle',
      symbolSize: 6,
      lineStyle: { color: colors[i] },
      itemStyle: { color: colors[i] },
    })),
  }
}

export function buildOption(card, palette) {
  if (card.kind === 'radar') return radarOption(card, palette)
  if (card.kind === 'line') return lineOption(card, palette)
  if (card.kind === 'bars') {
    return card.rows ? barsRowsOption(card, palette) : barsGroupedOption(card, palette)
  }
  throw new Error(`No ECharts option builder for card kind: ${card.kind}`)
}
```

- [ ] **Step 4: Run to verify pass**

Run: `npm run test -- echartsOptions` → PASS.

- [ ] **Step 5: Commit**

```bash
git add src/echartsOptions.js src/echartsOptions.test.js
git commit -m "feat(viz): pure ECharts option builders (radar, bars x2, dual-axis line)"
```

---

### Task 10: Renderers + VizPanel rewire + delete old charts

**Files:**
- Create: `siege_coach_frontend/src/components/charts/EChart.jsx`
- Create: `siege_coach_frontend/src/components/charts/TileRow.jsx`
- Create: `siege_coach_frontend/src/components/charts/RankCard.jsx`
- Create: `siege_coach_frontend/src/components/charts/FeedList.jsx`
- Modify: `siege_coach_frontend/src/components/VizPanel.jsx`
- Modify: `siege_coach_frontend/src/app.css`
- Delete: `siege_coach_frontend/src/components/charts/RadarChart.jsx`, `GaugeTiles.jsx`, `BarRows.jsx`, `radarGeometry.js`, `radarGeometry.test.js`

**Interfaces:**
- Consumes: `buildOption` from `../../echartsOptions.js`; card contracts.
- Produces: `RENDERERS` in VizPanel covering all 7 kinds.

- [ ] **Step 1: EChart wrapper**

```jsx
// src/components/charts/EChart.jsx
import ReactECharts from 'echarts-for-react'
import { buildOption } from '../../echartsOptions.js'

const HEIGHTS = { radar: 260, bars: 220, line: 240 }

function cssVar(name) {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim()
}

export default function EChart({ card }) {
  // Read at render time: App re-renders on theme toggle, so options track the theme.
  const palette = {
    text: cssVar('--text'), textDim: cssVar('--text-dim'), border: cssVar('--border'),
    accent: cssVar('--accent'), chart2: cssVar('--chart-2'), good: cssVar('--good'),
    bad: cssVar('--error'), panel: cssVar('--panel'),
  }
  return (
    <ReactECharts
      option={buildOption(card, palette)}
      notMerge
      style={{ height: HEIGHTS[card.kind] ?? 240, width: '100%' }}
    />
  )
}
```

- [ ] **Step 2: TileRow, RankCard, FeedList**

```jsx
// src/components/charts/TileRow.jsx
export default function TileRow({ card }) {
  return (
    <div className="tile-row">
      {card.tiles.map((tile, i) => (
        <div className="tile" key={i}>
          <p className="tile-label">{tile.label}</p>
          <p className={`rajdhani tile-value ${tile.tone ? `tile-${tile.tone}` : ''}`}>
            {tile.value}
          </p>
        </div>
      ))}
    </div>
  )
}
```

```jsx
// src/components/charts/RankCard.jsx
export default function RankCard({ card }) {
  return (
    <div className="rank-card">
      <p className="rajdhani rank-tier">{card.tier}</p>
      <p className="mono rank-points">{card.points}</p>
      {card.sub && <p className="rank-sub">{card.sub}</p>}
    </div>
  )
}
```

```jsx
// src/components/charts/FeedList.jsx
export default function FeedList({ card }) {
  return (
    <ol className="feed-list mono">
      {card.items.map((item, i) => (
        <li className="feed-item" key={i}>{item}</li>
      ))}
    </ol>
  )
}
```

- [ ] **Step 3: Rewire VizPanel**

Replace the imports and `RENDERERS` in `src/components/VizPanel.jsx` with:

```jsx
import EChart from './charts/EChart.jsx'
import TileRow from './charts/TileRow.jsx'
import RankCard from './charts/RankCard.jsx'
import FeedList from './charts/FeedList.jsx'
import DataTable from './charts/DataTable.jsx'

const RENDERERS = {
  radar: EChart,
  bars: EChart,
  line: EChart,
  tiles: TileRow,
  rank: RankCard,
  feed: FeedList,
  table: DataTable,
}
```
(The rest of the component is unchanged.)

- [ ] **Step 4: Delete the replaced components**

```bash
git rm src/components/charts/RadarChart.jsx src/components/charts/GaugeTiles.jsx src/components/charts/BarRows.jsx src/components/charts/radarGeometry.js src/components/charts/radarGeometry.test.js
```
Then grep for stale references — `grep -r "GaugeTiles\|BarRows\|RadarChart\|radarGeometry" src/` must return nothing.

- [ ] **Step 5: CSS — add new card styles, remove dead gauge/bar styles**

In `src/app.css`: delete the rule blocks whose selectors start with `.gauge-` and `.bar-` (they belonged to the deleted components — verify with a grep for `gauge-|bar-` in `src/` afterwards that no JSX still uses them). Append:

```css
/* Viz redesign cards */
.tile-row { display: grid; grid-template-columns: repeat(auto-fit, minmax(90px, 1fr)); gap: 8px; }
.tile { background: var(--inset); border: 1px solid var(--border); border-radius: 6px; padding: 10px 12px; }
.tile-label { margin: 0; font-size: 10px; letter-spacing: 0.08em; color: var(--text-dim); text-transform: uppercase; }
.tile-value { margin: 4px 0 0; font-size: 22px; font-weight: 700; }
.tile-good { color: var(--good); }
.tile-bad { color: var(--error); }

.rank-card { padding: 6px 2px; }
.rank-tier { margin: 0; font-size: 26px; font-weight: 700; color: var(--accent); }
.rank-points { margin: 2px 0 0; font-size: 14px; }
.rank-sub { margin: 6px 0 0; font-size: 11px; color: var(--text-dim); }

.feed-list { margin: 0; padding-left: 20px; max-height: 240px; overflow-y: auto; font-size: 12px; }
.feed-item { padding: 3px 0; color: var(--text-dim); }
```

- [ ] **Step 6: Verify build and full suite**

Run: `npm run test` → all pass. Run: `npm run build` → exits 0.

- [ ] **Step 7: Commit**

```bash
git add -A src/
git commit -m "feat(viz): ECharts + tile/rank/feed renderers, remove hand-rolled charts"
```

---

### Task 11: Live verification + CHANGELOG

**Files:**
- Modify: `CHANGELOG.md` (repo root)

**Interfaces:**
- Consumes: everything above, running end-to-end.

- [ ] **Step 1: Run the app**

Backend: `powershell -File scripts/dev-backend.ps1` (repo root). Frontend: `npm run dev` in `siege_coach_frontend/`. Open `http://localhost:5173`.

- [ ] **Step 2: Verify the four benchmark questions in the browser**

1. "How did I perform last match?" → 5 cards render (headline tiles with FINAL score and NO win/loss word, grouped round bars labeled R1+, engagement tiles, round table, play-by-play feed).
2. "What's my rank and K/D this season?" → rank card shows a tier NAME (e.g. "Platinum 5"), not a rank index; tiles show K/D; NO raw `season_id`/`rank` columns anywhere.
3. "Am I improving?" → line card with K/D + RP series over named seasons, plus table.
4. "What's my best operator?" → two bars cards (K/D and WIN RATE) plus table; then ask "which operator has my best win rate?" → win-rate bars only.

Also toggle dark/light and confirm charts recolor.

- [ ] **Step 3: Add the CHANGELOG entry**

Add a new version section at the top of `CHANGELOG.md` following the existing format: what shipped (descriptor-driven viz engine, ECharts, tightened fallback, 5-card match detail), eval status (presentation-only change: historical/live/API suites unaffected — state the scores from the most recent run), what the #57 research contributed, and pointers to #8 (close it), #60/#61 (follow-ups).

- [ ] **Step 4: Close issue #8 on GitHub**

Comment naming this branch/version and close as completed.

- [ ] **Step 5: Commit**

```bash
git add CHANGELOG.md
git commit -m "docs: CHANGELOG for viz pipeline redesign"
```

---

## Self-review checklist (done at plan-writing time)

- **Spec coverage:** card kinds (Tasks 9–10), per-shape mappings (5–7), question-aware metrics (6), fallback tightening (4), RP→tier (2), 1-based rounds (7), no-W/L rule (7), gauges removal (8), theming (1, 9, 10), testing policy (all), out-of-scope untouched. Covered.
- **Placeholders:** none — every step has code or an exact command.
- **Type consistency:** card contracts defined once at the top; Tasks 5–7 emit them, Task 9 consumes `radar/bars/line`, Task 10 maps all seven kinds.
