// src/rankIcons.test.js
import { describe, it, expect } from 'vitest'
import { rankTierAndIcon } from '../../src/utils/rankIcons.js'

const OLD_SEASON = 40   // < 42, pre-System Override
const NEW_SEASON = 42   // System Override onward

describe('rankTierAndIcon', () => {
  it('null rank_points -> Unranked, old-set unranked icon, any season', () => {
    expect(rankTierAndIcon(null, OLD_SEASON)).toMatchObject({ text: 'Unranked' })
    expect(rankTierAndIcon(null, OLD_SEASON).iconUrl).toMatch(/ranked_icons_old\/unranked\.png/)
    expect(rankTierAndIcon(null, NEW_SEASON).iconUrl).toMatch(/ranked_icons_old\/unranked\.png/)
  })
  it('rank_points: 0 -> Unranked, not Copper 5 (issue #178)', () => {
    expect(rankTierAndIcon(0, OLD_SEASON)).toMatchObject({ text: 'Unranked' })
    expect(rankTierAndIcon(0, OLD_SEASON).iconUrl).toMatch(/ranked_icons_old\/unranked\.png/)
    expect(rankTierAndIcon(0, NEW_SEASON).iconUrl).toMatch(/ranked_icons_old\/unranked\.png/)
  })
  it('pre-System-Override season: unchanged tier text, old-set icon', () => {
    const result = rankTierAndIcon(3041, OLD_SEASON)
    expect(result.text).toBe('Platinum 5')
    expect(result.iconUrl).toMatch(/ranked_icons_old\/platinum-5\.png/)
  })
  it('pre-System-Override Champions: flat text, old-set flat champion icon', () => {
    const result = rankTierAndIcon(4800, OLD_SEASON)
    expect(result.text).toBe('Champions')
    expect(result.iconUrl).toMatch(/ranked_icons_old\/champion\.png/)
  })
  it('System-Override-onward, below Champion: same division math, new-set icon', () => {
    const result = rankTierAndIcon(3041, NEW_SEASON)
    expect(result.text).toBe('Platinum 5')
    expect(result.iconUrl).toMatch(/ranked_icons_new\/platinum-5\.png/)
  })
  it('System-Override-onward Champion bands, researched against real tracker.network profiles', () => {
    expect(rankTierAndIcon(4500, NEW_SEASON)).toMatchObject({ text: 'Champions 5' })
    expect(rankTierAndIcon(4599, NEW_SEASON)).toMatchObject({ text: 'Champions 5' })
    expect(rankTierAndIcon(4600, NEW_SEASON)).toMatchObject({ text: 'Champions 4' })
    expect(rankTierAndIcon(4699, NEW_SEASON)).toMatchObject({ text: 'Champions 4' })
    expect(rankTierAndIcon(4700, NEW_SEASON)).toMatchObject({ text: 'Champions 3' })
    expect(rankTierAndIcon(4799, NEW_SEASON)).toMatchObject({ text: 'Champions 3' })
    expect(rankTierAndIcon(4800, NEW_SEASON)).toMatchObject({ text: 'Champions 2' })
    expect(rankTierAndIcon(4899, NEW_SEASON)).toMatchObject({ text: 'Champions 2' })
    expect(rankTierAndIcon(4900, NEW_SEASON)).toMatchObject({ text: 'Champions 1' })
    expect(rankTierAndIcon(9000, NEW_SEASON)).toMatchObject({ text: 'Champions 1' })
  })
  it('System-Override-onward Champion icon matches the computed band', () => {
    expect(rankTierAndIcon(4550, NEW_SEASON).iconUrl).toMatch(/ranked_icons_new\/champion-5\.png/)
    expect(rankTierAndIcon(4950, NEW_SEASON).iconUrl).toMatch(/ranked_icons_new\/champion-1\.png/)
  })
  it('missing season_id treated as pre-System-Override (safe default)', () => {
    const result = rankTierAndIcon(4800, undefined)
    expect(result.text).toBe('Champions')
    expect(result.iconUrl).toMatch(/ranked_icons_old\/champion\.png/)
  })
})
