import { describe, it, expect } from 'vitest'
import { toggleHidden } from '../../src/utils/replayToggles.js'

describe('toggleHidden', () => {
  it('adds a username not already in the set', () => {
    const result = toggleHidden(new Set(), 'GreasyJam')
    expect(result.has('GreasyJam')).toBe(true)
  })

  it('removes a username already in the set', () => {
    const result = toggleHidden(new Set(['GreasyJam']), 'GreasyJam')
    expect(result.has('GreasyJam')).toBe(false)
  })

  it('does not mutate the input set', () => {
    const input = new Set(['GreasyJam'])
    toggleHidden(input, 'GreasyJam')
    expect(input.has('GreasyJam')).toBe(true)
  })
})
