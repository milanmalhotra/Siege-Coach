// src/vizFormat.test.js
import { describe, it, expect } from 'vitest'
import { prettyLabel, fmtNumber, kdRatio, fmtClock } from '../../src/utils/vizFormat.js'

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
