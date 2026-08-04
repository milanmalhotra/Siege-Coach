import { describe, it, expect } from 'vitest'
import { frameAtElapsed, isDead, isFiring } from '../../src/utils/replayPlayback.js'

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

  it('linearly interpolates yaw between the two bracketing frames', () => {
    // FRAMES[0].yaw=0, FRAMES[1].yaw=10, halfway (f=0.5) -> 5.
    const result = frameAtElapsed(FRAMES, 0.1)
    expect(result.yaw).toBeCloseTo(5)
  })

  it('interpolates yaw the short way across the 0/360 boundary', () => {
    const frames = [
      { t: 0.0, x: 0, y: 0, z: 0, yaw: 350 },
      { t: 0.2, x: 0, y: 0, z: 0, yaw: 10 },
    ]
    // Naive linear interpolation would give 180 (the long way around); the short way
    // crosses 0/360 and should land near 0 at the halfway point.
    const result = frameAtElapsed(frames, 0.1)
    expect(result.yaw).toBeCloseTo(0)
  })

  it('holds yaw from whichever bracketing frame has a real value when the other is null', () => {
    const frames = [
      { t: 0.0, x: 0, y: 0, z: 0, yaw: null },
      { t: 0.2, x: 1, y: 0, z: 0, yaw: 10 },
    ]
    expect(frameAtElapsed(frames, 0.1).yaw).toBe(10)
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

describe('isFiring', () => {
  it('is false with no shot times', () => {
    expect(isFiring([], 5)).toBe(false)
    expect(isFiring(null, 5)).toBe(false)
  })

  it('is true for a brief window starting at a shot time, then false again', () => {
    expect(isFiring([10.0], 9.9)).toBe(false)
    expect(isFiring([10.0], 10.0)).toBe(true)
    expect(isFiring([10.0], 10.1)).toBe(true)
    expect(isFiring([10.0], 10.3)).toBe(false)
  })

  it('stays true across a burst of shots closer together than the window', () => {
    // Consecutive shots 0.1s apart (inside the pulse window) should read as one
    // continuous firing state, not flicker off between them.
    const shots = [10.0, 10.1, 10.2]
    expect(isFiring(shots, 10.15)).toBe(true)
    expect(isFiring(shots, 10.25)).toBe(true)
  })
})
