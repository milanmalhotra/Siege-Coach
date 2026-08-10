// src/rankTiers.test.js
import { describe, it, expect } from 'vitest'
import { tierFromRankPoints, tierAndDivision, tierThresholdsInRange, progressToNextTier } from '../../src/utils/rankTiers.js'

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
    expect(tierFromRankPoints(null)).toBe('Unranked')
    expect(tierFromRankPoints(undefined)).toBe('Unranked')
  })
  it('treats rank_points: 0 as Unranked, not a real Copper 5 rank (issue #178)', () => {
    expect(tierFromRankPoints(0)).toBe('Unranked')
  })
})

describe('tierAndDivision', () => {
  it('exposes the shared tier+division computation used by rankIcons.js', () => {
    expect(tierAndDivision(3041)).toEqual({ tier: 'Platinum', sub: 5 })
    expect(tierAndDivision(1000)).toEqual({ tier: 'Copper', sub: 5 })
  })
})

// Issue #142: the season-trend RP line needs tier-threshold crossings, not raw RP alone.
describe('tierThresholdsInRange', () => {
  it('returns only thresholds the plotted range actually spans', () => {
    expect(tierThresholdsInRange(2900, 3150)).toEqual([{ label: 'PLATINUM', value: 3000 }])
  })

  it('includes a threshold sitting exactly at the range edge', () => {
    expect(tierThresholdsInRange(3000, 3400)).toEqual([{ label: 'PLATINUM', value: 3000 }])
  })

  it('spans multiple tier crossings across a wide range', () => {
    expect(tierThresholdsInRange(1900, 3600)).toEqual([
      { label: 'SILVER', value: 2000 },
      { label: 'GOLD', value: 2500 },
      { label: 'PLATINUM', value: 3000 },
      { label: 'EMERALD', value: 3500 },
    ])
  })

  it('includes the Champions floor', () => {
    expect(tierThresholdsInRange(4400, 4600)).toEqual([{ label: 'CHAMPIONS', value: 4500 }])
  })

  it('returns nothing when the range never leaves one tier', () => {
    expect(tierThresholdsInRange(3050, 3090)).toEqual([])
  })

  it('returns nothing for a null or degenerate range', () => {
    expect(tierThresholdsInRange(null, 3000)).toEqual([])
    expect(tierThresholdsInRange(3000, null)).toEqual([])
    expect(tierThresholdsInRange(3000, 3000)).toEqual([])
  })
})

// Issue #216: "how far off is Diamond?" should be answerable from the rank card alone.
describe('progressToNextTier', () => {
  it('computes percent and RP remaining toward the next tier', () => {
    expect(progressToNextTier(3041)).toEqual({ nextLabel: 'EMERALD', rpToNext: 459, progressPct: 8 })
  })

  it('rounds up to 100% just short of the next threshold without claiming arrival', () => {
    expect(progressToNextTier(4499)).toEqual({ nextLabel: 'CHAMPIONS', rpToNext: 1, progressPct: 100 })
  })

  it('returns null at and above the Champions floor -- no next tier on this ladder', () => {
    expect(progressToNextTier(4500)).toBeNull()
    expect(progressToNextTier(9000)).toBeNull()
  })

  it('returns null for Unranked (0, null, undefined)', () => {
    expect(progressToNextTier(0)).toBeNull()
    expect(progressToNextTier(null)).toBeNull()
    expect(progressToNextTier(undefined)).toBeNull()
  })

  it('clamps a below-floor value to 0% progress without a negative bar', () => {
    expect(progressToNextTier(800)).toEqual({ nextLabel: 'BRONZE', rpToNext: 700, progressPct: 0 })
  })

  it('reads 0% exactly at a tier floor', () => {
    expect(progressToNextTier(3000)).toEqual({ nextLabel: 'EMERALD', rpToNext: 500, progressPct: 0 })
  })
})
