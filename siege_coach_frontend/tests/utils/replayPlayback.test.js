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

  it('returns the exact frame object at an exact sample time', () => {
    expect(frameAtElapsed(FRAMES, 0.2)).toBe(FRAMES[1])
  })

  it('linearly interpolates position between the two bracketing frames', () => {
    // Halfway between FRAMES[0] (x=0, t=0.0) and FRAMES[1] (x=1, t=0.2).
    const result = frameAtElapsed(FRAMES, 0.1)
    expect(result.x).toBeCloseTo(0.5)
    expect(result.y).toBeCloseTo(0)
    expect(result.z).toBeCloseTo(0)
    expect(result.t).toBe(0.1)
  })

  it('holds yaw from the earlier frame rather than interpolating it', () => {
    // FRAMES[0].yaw=0, FRAMES[1].yaw=10 -- interpolating would give 5, holding gives 0.
    const result = frameAtElapsed(FRAMES, 0.1)
    expect(result.yaw).toBe(0)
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
