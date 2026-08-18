import { describe, it, expect } from 'vitest'
import { isBootstrapping, bootstrapProgressPercent, bootstrapLabel } from '../../src/utils/bootstrapStatus.js'

describe('bootstrapStatus', () => {
  it('only holds the form while restoring', () => {
    expect(isBootstrapping(null)).toBe(false)
    expect(isBootstrapping({ state: 'idle' })).toBe(false)
    expect(isBootstrapping({ state: 'done' })).toBe(false)
    expect(isBootstrapping({ state: 'error' })).toBe(false)
    expect(isBootstrapping({ state: 'restoring' })).toBe(true)
  })

  it('computes a clamped byte percentage or null when totals are unknown', () => {
    expect(bootstrapProgressPercent(null)).toBe(null)
    expect(bootstrapProgressPercent({ state: 'restoring', bytes_total: 0 })).toBe(null)
    expect(bootstrapProgressPercent({ bytes_done: 25, bytes_total: 100 })).toBe(25)
    expect(bootstrapProgressPercent({ bytes_done: 250, bytes_total: 100 })).toBe(100)
  })

  it('labels with table progress', () => {
    expect(bootstrapLabel({ state: 'restoring', tables_done: 3, tables_total: 28 })).toBe('Preparing example data (3/28 tables)…')
    expect(bootstrapLabel({ state: 'restoring' })).toBe('Preparing example data…')
    expect(bootstrapLabel({ state: 'done' })).toBe('')
  })
})
