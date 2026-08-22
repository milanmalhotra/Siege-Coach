// src/vizFormat.test.js
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import {
  prettyLabel, fmtNumber, kdRatio, fmtClock, fmtDaysAgo, fmtDuration, fmtCell,
} from '../../src/utils/vizFormat.js'

describe('vizFormat', () => {
  it('prettyLabel uppercases and de-underscores', () => {
    expect(prettyLabel('kd_ratio')).toBe('KD RATIO')
    expect(prettyLabel('rank_points')).toBe('RANK POINTS')
  })
  it('prettyLabel spells the two win rates out in full (issue #299)', () => {
    expect(prettyLabel('round_win_percent')).toBe('ROUND WIN RATE')
    expect(prettyLabel('match_win_percent')).toBe('MATCH WIN RATE')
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

// Issue #145: a raw 0.71 next to a raw 21.4 in the same table forces the player to
// mentally normalize two different unit conventions.
describe('fmtCell', () => {
  it('appends % to a _pct column, rounded to 2dp', () => {
    expect(fmtCell('shot_accuracy_pct', 21.4, [21.4, 33.333])).toBe('21.4%')
    expect(fmtCell('shot_accuracy_pct', 33.333, [21.4, 33.333])).toBe('33.33%')
  })
  it('also handles the _percent spelling (headshot_percent, match_win_percent -- live API naming)', () => {
    expect(fmtCell('match_win_percent', 53.43, [53.43, 51.61])).toBe('53.43%')
  })
  it('rescales a whole _rate column that is anomalously 0-1 fractional', () => {
    // This app's own convention (api-contract.md) is 0-100 for every *_win_rate field --
    // a raw SQL AVG(boolean) can violate that and come back 0-1 instead.
    expect(fmtCell('shot_first_win_rate', 0.71, [0.71, 0.38])).toBe('71%')
    expect(fmtCell('shot_first_win_rate', 0.38, [0.71, 0.38])).toBe('38%')
  })
  it('leaves an already 0-100-scale _rate column alone (just appends %)', () => {
    expect(fmtCell('shot_first_win_rate', 71.43, [71.43, 38.2])).toBe('71.43%')
  })
  it('a single out-of-range value in the column is enough to disable rescaling', () => {
    // Whole-column decision, not per-cell -- one 0-100-scale row proves the column isn't
    // fractional, so a coincidental 0 or 1 elsewhere in the same column must not get scaled.
    expect(fmtCell('win_rate', 0, [0, 71.43])).toBe('0%')
  })
  it('does not touch a _ratio column -- kd_ratio is a real ratio, not a percentage', () => {
    expect(fmtCell('kd_ratio', 1.5, [1.5, 0.8])).toBe('1.5')
  })
  it('non-numeric and null/undefined values pass through the existing dash convention', () => {
    expect(fmtCell('map', 'Border', ['Border'])).toBe('Border')
    expect(fmtCell('shot_accuracy_pct', null, [null])).toBe('—')
    expect(fmtCell('shot_accuracy_pct', undefined, [undefined])).toBe('—')
  })
  it('an unsuffixed numeric column renders as a plain string, untouched', () => {
    expect(fmtCell('kills', 130, [130, 45])).toBe('130')
  })
})

describe('fmtClock', () => {
  it('formats countdown seconds as m:ss', () => {
    expect(fmtClock(81)).toBe('1:21')
    expect(fmtClock(9)).toBe('0:09')
    expect(fmtClock(0)).toBe('0:00')
    expect(fmtClock(113)).toBe('1:53')
  })

  it('returns a dash for a missing or non-numeric timestamp', () => {
    expect(fmtClock(null)).toBe('—')
    expect(fmtClock(undefined)).toBe('—')
  })
})

describe('fmtDaysAgo', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-08-10T12:00:00Z'))
  })
  afterEach(() => {
    vi.useRealTimers()
  })

  it('returns Today for a match played earlier the same day', () => {
    expect(fmtDaysAgo('2026-08-10T08:00:00Z')).toBe('Today')
  })
  it('returns Yesterday for a match played the previous day', () => {
    expect(fmtDaysAgo('2026-08-09T23:00:00Z')).toBe('Yesterday')
  })
  it('returns "N days ago" under 30 days', () => {
    expect(fmtDaysAgo('2026-08-05T12:00:00Z')).toBe('5 days ago')
  })
  it('falls back to a plain date at 30+ days', () => {
    expect(fmtDaysAgo('2026-07-01T12:00:00Z')).toBe('Jul 1, 2026')
  })
  it('returns null for missing or unparseable input', () => {
    expect(fmtDaysAgo(null)).toBeNull()
    expect(fmtDaysAgo(undefined)).toBeNull()
    expect(fmtDaysAgo('not-a-date')).toBeNull()
  })
})

describe('fmtDuration', () => {
  it('formats minutes under an hour as "N min"', () => {
    expect(fmtDuration(23)).toBe('23 min')
    expect(fmtDuration(22.6)).toBe('23 min')
  })
  it('formats an hour or more as "Hh Mm"', () => {
    expect(fmtDuration(75)).toBe('1h 15m')
  })
  it('returns null for missing input', () => {
    expect(fmtDuration(null)).toBeNull()
    expect(fmtDuration(undefined)).toBeNull()
  })
})
