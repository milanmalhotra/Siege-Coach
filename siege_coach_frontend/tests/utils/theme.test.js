import { describe, it, expect } from 'vitest'
import { getInitialTheme } from '../../src/utils/theme.js'

describe('getInitialTheme', () => {
  it('defaults to dark when nothing is stored', () => {
    expect(getInitialTheme(null)).toBe('dark')
  })
  it('honors a stored light preference', () => {
    expect(getInitialTheme('light')).toBe('light')
  })
  it('falls back to dark on garbage', () => {
    expect(getInitialTheme('neon')).toBe('dark')
  })
})
