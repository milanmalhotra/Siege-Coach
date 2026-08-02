// src/operatorIcons.test.js
import { describe, it, expect } from 'vitest'
import { operatorIconUrl } from '../../src/utils/operatorIcons.js'

describe('operatorIconUrl', () => {
  it('resolves a plain single-word operator name', () => {
    expect(operatorIconUrl('Ace')).toMatch(/ace\.svg/)
  })
  it('resolves a two-word operator name by stripping the space', () => {
    expect(operatorIconUrl('Solid Snake')).toMatch(/solidsnake\.svg/)
  })
  it('resolves accented names via diacritic stripping', () => {
    expect(operatorIconUrl('Tubarão')).toMatch(/tubarao\.svg/)
    expect(operatorIconUrl('Capitão')).toMatch(/capitao\.svg/)
    expect(operatorIconUrl('Jäger')).toMatch(/jager\.svg/)
  })
  it('resolves Nøkk via the explicit o-with-stroke special case (NFD alone does not decompose ø)', () => {
    expect(operatorIconUrl('Nøkk')).toMatch(/nokk\.svg/)
  })
  it('returns null for generic "Recruit" -- only 5 color-variant files exist, no generic match', () => {
    expect(operatorIconUrl('Recruit')).toBeNull()
  })
  it('returns null for an unknown/future operator name', () => {
    expect(operatorIconUrl('Some Future Operator')).toBeNull()
  })
  it('returns null for empty/missing input', () => {
    expect(operatorIconUrl(undefined)).toBeNull()
    expect(operatorIconUrl(null)).toBeNull()
    expect(operatorIconUrl('')).toBeNull()
  })
})
