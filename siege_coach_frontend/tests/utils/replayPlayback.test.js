import { describe, it, expect } from 'vitest'
import { frameAtElapsed, isDead } from '../../src/utils/replayPlayback.js'

const FRAMES = [
  { t: 0.0, x: 0, y: 0, z: 0, yaw: 0 },
  { t: 0.2, x: 1, y: 0, z: 0, yaw: 10 },
  { t: 0.4, x: 2, y: 0, z: 0, yaw: 20 },
]

describe('frameAtElapsed', () => {
  it('returns null for an empty frame list', () => {
    expect(frameAtElapsed([], 0.2)).toBeNull()
  })

  it('clamps to the first frame before round start', () => {
    expect(frameAtElapsed(FRAMES, -1)).toBe(FRAMES[0])
  })

  it('clamps to the last frame after round end', () => {
    expect(frameAtElapsed(FRAMES, 999)).toBe(FRAMES[2])
  })

  it('returns the nearest frame for a time in between', () => {
    expect(frameAtElapsed(FRAMES, 0.21)).toBe(FRAMES[1])
  })
})

describe('isDead', () => {
  it('is false with no death record', () => {
    expect(isDead(null, 5)).toBe(false)
  })

  it('is false before the death time and true at/after it', () => {
    const death = { t: 1.0, x: 0, y: 0, z: 0 }
    expect(isDead(death, 0.9)).toBe(false)
    expect(isDead(death, 1.0)).toBe(true)
    expect(isDead(death, 5.0)).toBe(true)
  })
})
