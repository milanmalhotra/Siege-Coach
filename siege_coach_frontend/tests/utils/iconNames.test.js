// src/iconNames.test.js
import { describe, it, expect } from 'vitest'
import { normalizeIconName, globToBasenameMap } from '../../src/utils/iconNames.js'

describe('normalizeIconName', () => {
  it('lowercases and strips non-alphanumeric characters', () => {
    expect(normalizeIconName('R4-C')).toBe('r4c')
    expect(normalizeIconName('Solid Snake')).toBe('solidsnake')
  })
  it('strips diacritics via NFD normalization', () => {
    expect(normalizeIconName('Tubarão')).toBe('tubarao')
    expect(normalizeIconName('Jäger')).toBe('jager')
  })
  it('handles ø via the explicit special case (NFD alone does not decompose it)', () => {
    expect(normalizeIconName('Nøkk')).toBe('nokk')
  })
})

describe('globToBasenameMap', () => {
  it('maps a glob result keyed by full path to one keyed by basename without extension', () => {
    const glob = {
      '../../resources/weapons/r4c.svg': 'url-a',
      '../../resources/weapons/mp5.svg': 'url-b',
    }
    expect(globToBasenameMap(glob)).toEqual({ r4c: 'url-a', mp5: 'url-b' })
  })
})
