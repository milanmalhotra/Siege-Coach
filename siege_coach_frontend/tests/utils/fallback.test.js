import { describe, it, expect } from 'vitest'
import { fallbackCards, classifyColumn } from '../../src/utils/fallback.js'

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
    // 3 rows, not 2 -- a 2-row win_pct result now reuses the rate-comparison card instead
    // (issue #225), a separate concern from this test's own (metric picking).
    const rows = [
      { operator: 'Ace', kills: 100, win_pct: 61 },
      { operator: 'Mute', kills: 220, win_pct: 41 },
      { operator: 'Thorn', kills: 150, win_pct: 55 },
    ]
    const bars = fallbackCards(rows).find((c) => c.kind === 'bars')
    expect(bars.title).toBe('WIN PCT')
    // toMatchObject, not toEqual -- the fixture's labels are real operator names, so issue
    // #207's icon detection legitimately adds an `icon` field; this test's own concern is
    // metric picking, not icon presence (covered by its own describe block above).
    expect(bars.rows[0]).toMatchObject({ label: 'Ace', value: 61, display: '61' })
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
  it('drops a string-valued denied column (season) even though it type-checks as label-ish', () => {
    const rows = [{
      season: 'Y1S1', map: 'Border', mode: 'bomb',
      kills: 9, deaths: 7, kd_ratio: 1.29, wins: 3,
    }]
    const table = fallbackCards(rows).find((c) => c.kind === 'table')
    expect(table.columns).toEqual(['MAP', 'MODE', 'KD RATIO', 'KILLS', 'DEATHS', 'WINS'])
    expect(table.columns).not.toContain('SEASON')
  })
  it('keeps null rendering and the 8-row cap', () => {
    const rows = Array.from({ length: 10 }, (_, i) => ({ op: `o${i}`, v: i === 0 ? null : i }))
    const table = fallbackCards(rows).find((c) => c.kind === 'table')
    expect(table.rows).toHaveLength(8)
    expect(table.rows[0][1]).toBe('—')
  })
})

// Issue #139: a single-number answer was buried in a one-cell "RESULT DATA" table --
// visually heavier than the answer itself.
describe('table cell formatting (issue #145)', () => {
  it('rescales an anomalous 0-1 fractional _rate column and appends % consistently', () => {
    // Observed live 2026-08-10: shot_first_win_rate 0.71 rendered as a raw decimal right
    // next to shot_accuracy_pct 21.4 with no % sign at all -- two unnormalized conventions
    // in the same table.
    const rows = [
      { operator: 'Ash', shot_first_win_rate: 0.71, shot_accuracy_pct: 21.4 },
      { operator: 'Mute', shot_first_win_rate: 0.38, shot_accuracy_pct: 33.3 },
    ]
    const table = fallbackCards(rows).find((c) => c.kind === 'table')
    expect(table.rows[0]).toEqual(['Ash', '71%', '21.4%'])
    expect(table.rows[1]).toEqual(['Mute', '38%', '33.3%'])
  })
})

describe('single-row tiles (issue #139)', () => {
  it('renders a lone scalar as a stat tile, not a table', () => {
    const cards = fallbackCards([{ total_kills: 4231 }], 'how many kills do I have?')
    expect(cards).toEqual([
      { kind: 'tiles', tiles: [{ label: 'TOTAL KILLS', value: '4231' }] },
    ])
  })

  it('includes label-ish string fields as tiles alongside the numbers', () => {
    const cards = fallbackCards([{ map: 'Border', win_rate: 55.2 }], 'best map?')
    expect(cards).toEqual([
      { kind: 'tiles', tiles: [
        { label: 'MAP', value: 'Border' },
        { label: 'WIN RATE', value: '55.2' },
      ] },
    ])
  })

  it('excludes denied and null fields from the tiles', () => {
    const cards = fallbackCards([{ match_id: 9, kills: 3, deaths: null }], 'kills?')
    expect(cards[0].tiles).toEqual([{ label: 'KILLS', value: '3' }])
  })

  it('keeps the table for a wide single row (more than 3 numeric fields)', () => {
    const cards = fallbackCards([{ kills: 9, deaths: 7, wins: 3, losses: 2 }], 'record?')
    expect(cards.map((c) => c.kind)).toEqual(['table'])
  })

  it('keeps the table when nothing survives the deny/null filters', () => {
    const cards = fallbackCards([{ season_id: 42, rank: 22 }], 'rank?')
    expect(cards.map((c) => c.kind)).toEqual(['table'])
  })
})

// Issue #207: the historical SQL path has zero dedicated visualization -- when a fallback
// bar chart's label column is entirely real operator names, attach icons (already vendored
// via operatorIcons.js) instead of leaving it text-only, matching the live path's polish.
// Issue #225: deferred out of #207 -- a two-row historical SQL result reuses the
// rate-comparison card only when a real detection heuristic confirms a genuine 0-100 rate
// semantic (metric name AND value range), never for an arbitrary two-row result that could
// just as easily be counts.
describe('two-row rate-comparison detection (issue #225)', () => {
  it('reuses rate-comparison for a genuine 0-100 rate metric', () => {
    const rows = [
      { side: 'Attacker', win_pct: 61.4 },
      { side: 'Defender', win_pct: 48.2 },
    ]
    const cards = fallbackCards(rows)
    expect(cards.map((c) => c.kind)).toEqual(['rate-comparison', 'table'])
    expect(cards[0]).toMatchObject({
      title: 'WIN PCT',
      bars: [
        { label: 'Attacker', value: 61.4, display: '61%' },
        { label: 'Defender', value: 48.2, display: '48%' },
      ],
      verdict: 'Attacker leads by 13 pts.',
    })
  })

  it('rescales an anomalous 0-1 fractional rate before comparing, same convention as fmtCell', () => {
    const rows = [
      { side: 'Attacker', win_rate: 0.61 },
      { side: 'Defender', win_rate: 0.48 },
    ]
    const cards = fallbackCards(rows)
    expect(cards[0].kind).toBe('rate-comparison')
    expect(cards[0].bars.map((b) => b.display)).toEqual(['61%', '48%'])
  })

  it('says "Even split" when both rates round to the same value', () => {
    const rows = [
      { side: 'Attacker', win_pct: 50.1 },
      { side: 'Defender', win_pct: 49.9 },
    ]
    const cards = fallbackCards(rows)
    expect(cards[0].verdict).toBe('Even split.')
  })

  it('does not reuse rate-comparison for a non-rate metric (e.g. raw counts)', () => {
    const rows = [
      { map: 'Bank', picks: 340 },
      { map: 'Chalet', picks: 210 },
    ]
    const cards = fallbackCards(rows)
    expect(cards.map((c) => c.kind)).toEqual(['bars', 'table'])
  })

  it('does not reuse rate-comparison for a rate-named metric outside 0-100 after rescaling', () => {
    // kd_ratio-style values (e.g. 1.5) look rate-named-adjacent by regex but aren't a rate.
    const rows = [
      { side: 'Attacker', avg_rate: 340 },
      { side: 'Defender', avg_rate: 210 },
    ]
    const cards = fallbackCards(rows)
    expect(cards.map((c) => c.kind)).toEqual(['bars', 'table'])
  })

  it('does not apply to more than two rows -- stays a ranked bars chart', () => {
    const rows = [
      { side: 'Attacker', win_pct: 61 },
      { side: 'Defender', win_pct: 48 },
      { side: 'Both', win_pct: 55 },
    ]
    const cards = fallbackCards(rows)
    expect(cards.map((c) => c.kind)).toEqual(['bars', 'table'])
  })
})

describe('operator-icon detection on fallback bars (issue #207)', () => {
  // kills, not win_pct -- a 2-row rate-named metric now reuses the rate-comparison card
  // instead (issue #225), a separate concern from icon detection.
  it('attaches an icon per row when every label resolves to a real operator', () => {
    const rows = [
      { operator: 'Ash', kills: 61 },
      { operator: 'Mute', kills: 41 },
    ]
    const bars = fallbackCards(rows).find((c) => c.kind === 'bars')
    expect(bars.rows[0].icon).toMatch(/ash\.svg/)
    expect(bars.rows[1].icon).toMatch(/mute\.svg/)
  })

  it('omits icons entirely when even one label does not resolve to an operator', () => {
    const rows = [
      { map: 'Bank', kills: 61 },
      { map: 'Chalet', kills: 41 },
    ]
    const bars = fallbackCards(rows).find((c) => c.kind === 'bars')
    expect(bars.rows.every((r) => r.icon === undefined)).toBe(true)
  })

  it('omits icons when only some labels resolve (mixed real/fake names)', () => {
    const rows = [
      { operator: 'Ash', kills: 61 },
      { operator: 'NotARealOperator', kills: 41 },
    ]
    const bars = fallbackCards(rows).find((c) => c.kind === 'bars')
    expect(bars.rows.every((r) => r.icon === undefined)).toBe(true)
  })
})

describe('question-aware metric picking (issue #209)', () => {
  const rows = [
    { operator: 'Ash', wins: 120, win_pct: 48 },
    { operator: 'Ace', wins: 80, win_pct: 61 },
    { operator: 'Mute', wins: 95, win_pct: 55 },
  ]

  it('charts the asked metric even when a rate-like column exists', () => {
    const bars = fallbackCards(rows, 'which operator had the most wins')
      .find((c) => c.kind === 'bars')
    expect(bars.title).toBe('WINS')
    expect(bars.rows[0].label).toBe('Ash')
  })

  it('still picks the rate column when the question asks for a rate', () => {
    const bars = fallbackCards(rows, 'which operator has the best win rate')
      .find((c) => c.kind === 'bars')
    expect(bars.title).toBe('WIN PCT')
    expect(bars.rows[0].label).toBe('Ace')
  })

  it('falls back to regex preference when the question matches no column', () => {
    const bars = fallbackCards(rows, 'how am I doing lately')
      .find((c) => c.kind === 'bars')
    expect(bars.title).toBe('WIN PCT')
  })

  it('keeps the old behavior when no question is given', () => {
    const bars = fallbackCards(rows).find((c) => c.kind === 'bars')
    expect(bars.title).toBe('WIN PCT')
  })

  it('matches k/d spellings to kd-like columns', () => {
    const kdRows = [
      { operator: 'Ash', kills: 200, kd: 1.1 },
      { operator: 'Ace', kills: 150, kd: 1.4 },
    ]
    const bars = fallbackCards(kdRows, 'best k/d by operator').find((c) => c.kind === 'bars')
    expect(bars.title).toBe('KD')
  })

  it('sorts the table by a question-matched metric and highlights the top row', () => {
    const table = fallbackCards(rows, 'which operator had the most wins')
      .find((c) => c.kind === 'table')
    expect(table.rows.map((r) => r[0])).toEqual(['Ash', 'Mute', 'Ace'])
    expect(table.highlightRow).toBe(0)
  })

  it('leaves table order untouched when the metric was only regex-guessed', () => {
    const table = fallbackCards(rows, 'how am I doing lately')
      .find((c) => c.kind === 'table')
    expect(table.rows.map((r) => r[0])).toEqual(['Ash', 'Ace', 'Mute'])
    expect(table.highlightRow).toBeUndefined()
  })

  it('sorts and highlights the table even when rows exceed the bar-card cap', () => {
    const many = Array.from({ length: 14 }, (_, i) => ({
      operator: `op${i}`, wins: i, win_pct: 50,
    }))
    const cards = fallbackCards(many, 'most wins by operator')
    expect(cards.map((c) => c.kind)).toEqual(['table'])
    const table = cards[0]
    expect(table.rows[0][0]).toBe('op13')
    expect(table.highlightRow).toBe(0)
  })
})
