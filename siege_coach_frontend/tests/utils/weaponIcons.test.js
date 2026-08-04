// src/weaponIcons.test.js
import { describe, it, expect } from 'vitest'
import { weaponIconUrl } from '../../src/utils/weaponIcons.js'

describe('weaponIconUrl', () => {
  it('resolves a plain single-word weapon name', () => {
    expect(weaponIconUrl('MP5')).toMatch(/mp5\.svg/)
  })
  it('resolves a hyphenated weapon name by stripping the hyphen', () => {
    expect(weaponIconUrl('R4-C')).toMatch(/r4c\.svg/)
  })
  it('resolves a two-word weapon name by stripping the space', () => {
    expect(weaponIconUrl('M45 MEUSOC')).toMatch(/m45meusoc\.svg/)
  })
  it('returns null for an unknown/future weapon name', () => {
    expect(weaponIconUrl('Some Future Weapon')).toBeNull()
  })
  it('returns null for empty/missing input', () => {
    expect(weaponIconUrl(undefined)).toBeNull()
    expect(weaponIconUrl(null)).toBeNull()
    expect(weaponIconUrl('')).toBeNull()
  })
})
