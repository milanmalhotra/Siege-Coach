import { describe, it, expect } from 'vitest'
import { nextPollState, MAX_CONSECUTIVE_POLL_FAILURES } from '../../src/utils/pollState.js'

describe('nextPollState', () => {
  it('continues and resets the failure count on an in-progress success', () => {
    const result = nextPollState(3, { type: 'success', status: { state: 'scanning' } })
    expect(result).toEqual({ action: 'continue', failureCount: 0 })
  })

  it('finishes on a success reporting state=done', () => {
    const result = nextPollState(2, { type: 'success', status: { state: 'done' } })
    expect(result).toEqual({ action: 'finish', failureCount: 0 })
  })

  it('finishes on a success reporting state=error', () => {
    const result = nextPollState(0, { type: 'success', status: { state: 'error' } })
    expect(result).toEqual({ action: 'finish', failureCount: 0 })
  })

  it('continues and increments the failure count on a failure below the threshold', () => {
    const result = nextPollState(0, { type: 'failure' })
    expect(result).toEqual({ action: 'continue', failureCount: 1 })
  })

  it('bails into an error action once failures reach the max threshold', () => {
    const result = nextPollState(MAX_CONSECUTIVE_POLL_FAILURES - 1, { type: 'failure' })
    expect(result).toEqual({ action: 'error', failureCount: MAX_CONSECUTIVE_POLL_FAILURES })
  })

  it('a success after failures resets the failure count back to 0', () => {
    const result = nextPollState(4, { type: 'success', status: { state: 'scanning' } })
    expect(result.failureCount).toBe(0)
  })
})
