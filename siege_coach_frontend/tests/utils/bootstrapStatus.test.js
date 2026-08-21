import { describe, it, expect } from 'vitest'
import { isBootstrapping, isBootstrapError, bootstrapProgressPercent, bootstrapLabel, nextBootstrapPoll, MAX_BOOTSTRAP_POLL_FAILURES, shouldReingestAfterRestore } from '../../src/utils/bootstrapStatus.js'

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

describe('nextBootstrapPoll', () => {
  it('continues while restoring and resets the failure count', () => {
    expect(nextBootstrapPoll(3, { type: 'success', status: { state: 'restoring' } }))
      .toEqual({ action: 'continue', failureCount: 0 })
  })

  it('settles on idle, done, and error (the caller renders error itself)', () => {
    for (const state of ['idle', 'done', 'error']) {
      expect(nextBootstrapPoll(0, { type: 'success', status: { state } }))
        .toEqual({ action: 'settled', failureCount: 0 })
    }
  })

  it('retries transient failures and only gives up after the cap', () => {
    let failureCount = 0
    for (let i = 1; i < MAX_BOOTSTRAP_POLL_FAILURES; i++) {
      const d = nextBootstrapPoll(failureCount, { type: 'failure' })
      expect(d.action).toBe('continue')
      failureCount = d.failureCount
    }
    expect(nextBootstrapPoll(failureCount, { type: 'failure' }))
      .toEqual({ action: 'unreachable', failureCount: MAX_BOOTSTRAP_POLL_FAILURES })
  })

  it('a success between failures resets the streak', () => {
    const afterFailure = nextBootstrapPoll(0, { type: 'failure' })
    const afterSuccess = nextBootstrapPoll(afterFailure.failureCount, { type: 'success', status: { state: 'restoring' } })
    expect(afterSuccess.failureCount).toBe(0)
  })
})

describe('isBootstrapError', () => {
  it('flags only the error state', () => {
    expect(isBootstrapError({ state: 'error', error: 'disk full' })).toBe(true)
    expect(isBootstrapError({ state: 'restoring' })).toBe(false)
    expect(isBootstrapError(null)).toBe(false)
  })
})

describe('bootstrapLabel during verification', () => {
  it('says what the restore is doing once loading gives way to checking', () => {
    expect(bootstrapLabel({ state: 'restoring', phase: 'verifying', tables_done: 28, tables_total: 28 }))
      .toBe('Checking example data…')
  })

  it('still counts tables while loading', () => {
    expect(bootstrapLabel({ state: 'restoring', phase: 'loading', tables_done: 3, tables_total: 28 }))
      .toBe('Preparing example data (3/28 tables)…')
  })
})

describe('shouldReingestAfterRestore', () => {
  const profile = { gamertag: 'GreasyJam', replayDir: 'C:/replays' }

  it('re-ingests once a restore that replaced data has finished', () => {
    expect(shouldReingestAfterRestore({ state: 'done', replaced: true }, profile)).toBe(true)
  })

  it('leaves a first run alone: an empty database discarded nothing', () => {
    expect(shouldReingestAfterRestore({ state: 'done', replaced: false }, profile)).toBe(false)
  })

  it('waits for the restore to finish', () => {
    expect(shouldReingestAfterRestore({ state: 'restoring', replaced: true }, profile)).toBe(false)
    expect(shouldReingestAfterRestore({ state: 'error', replaced: true }, profile)).toBe(false)
    expect(shouldReingestAfterRestore(null, profile)).toBe(false)
  })

  it('has nothing to re-ingest without a replay folder', () => {
    const replaced = { state: 'done', replaced: true }
    expect(shouldReingestAfterRestore(replaced, null)).toBe(false)
    expect(shouldReingestAfterRestore(replaced, { gamertag: 'x', replayDir: '' })).toBe(false)
    // Example Data's matches ARE the seed, so the restore just put them back.
    expect(shouldReingestAfterRestore(replaced, { gamertag: 'GreasyJam', replayDir: null, example: true })).toBe(false)
  })
})
