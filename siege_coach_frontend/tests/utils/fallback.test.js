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
