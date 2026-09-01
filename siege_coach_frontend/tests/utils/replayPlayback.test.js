import { describe, it, expect } from 'vitest'
import { frameAtElapsed, isDead, isFiring } from '../../src/utils/replayPlayback.js'

// Spacing stays inside GAP_HOLD_S so these exercise the interpolation path. A wider gap is
// held instead, which the dedicated long-gap test covers.
const FRAMES = [
  { t: 0.0, x: 0, y: 0, z: 0, yaw: 0 },
  { t: 0.1, x: 1, y: 0, z: 0, yaw: 10 },
  { t: 0.2, x: 2, y: 0, z: 0, yaw: 20 },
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
    expect(frameAtElapsed(FRAMES, 0.1)).toBe(FRAMES[1])
  })

  it('linearly interpolates position between the two bracketing frames', () => {
    // Halfway between FRAMES[0] (x=0, t=0.0) and FRAMES[1] (x=1, t=0.1).
    const result = frameAtElapsed(FRAMES, 0.05)
    expect(result.x).toBeCloseTo(0.5)
    expect(result.y).toBeCloseTo(0)
    expect(result.z).toBeCloseTo(0)
    expect(result.t).toBe(0.05)
  })

  it('linearly interpolates yaw between the two bracketing frames', () => {
    // FRAMES[0].yaw=0, FRAMES[1].yaw=10, halfway (f=0.5) -> 5.
    const result = frameAtElapsed(FRAMES, 0.05)
    expect(result.yaw).toBeCloseTo(5)
  })

  it('interpolates yaw the short way across the 0/360 boundary', () => {
    const frames = [
      { t: 0.0, x: 0, y: 0, z: 0, yaw: 350 },
      { t: 0.1, x: 0, y: 0, z: 0, yaw: 10 },
    ]
    // Naive linear interpolation would give 180 (the long way around); the short way
    // crosses 0/360 and should land near 0 at the halfway point.
    const result = frameAtElapsed(frames, 0.05)
    expect(result.yaw).toBeCloseTo(0)
  })

  it('holds yaw from whichever bracketing frame has a real value when the other is null', () => {
    const frames = [
      { t: 0.0, x: 0, y: 0, z: 0, yaw: null },
      { t: 0.1, x: 1, y: 0, z: 0, yaw: 10 },
    ]
    expect(frameAtElapsed(frames, 0.05).yaw).toBe(10)
  })

  // Native frames land on the recording's own ticks, so spacing is uneven and a round gap
  // can be far wider than a tick.
  const NATIVE = [
    { t: 0.0, x: 0, y: 0, z: 0, yaw: 0, lean: 0 },
    { t: 0.035, x: 1, y: 0, z: 0, yaw: 0, lean: 1 },
    { t: 0.07, x: 2, y: 0, z: 0, yaw: 10, lean: 1 },
    { t: 1.5, x: 3, y: 0, z: 0, yaw: 10, lean: -1 },
  ]

  it('finds the bracketing pair across a wide gap in a non-uniform list', () => {
    // Uniform-step math would read step=0.035, compute rawIndex=21.4 for t=0.75 and clamp to
    // the LAST frame, reporting x=3. The search selects the pair bracketing 0.75 instead, and
    // since that gap far exceeds GAP_HOLD_S the earlier frame is held rather than blended.
    expect(frameAtElapsed(NATIVE, 0.75)).toBe(NATIVE[2])
  })

  it('interpolates within a single native tick', () => {
    const result = frameAtElapsed(NATIVE, 0.0525)
    expect(result.x).toBeCloseTo(1.5)
  })

  it('carries lean onto an interpolated frame, held from the earlier frame', () => {
    // Queried inside a real tick gap so this is the interpolation branch, which the
    // interpolated x proves. Lean is categorical, so it holds while position moves.
    const result = frameAtElapsed(NATIVE, 0.0175)
    expect(result.x).toBeCloseTo(0.5)
    expect(result.lean).toBe(0)
  })

  it('holds a real lean value across a genuine interpolation, never blending it', () => {
    // Adjacent frames with opposite lean, queried strictly between them. Asserting the
    // interpolated position too proves this is the interpolation branch rather than a
    // clamp or an identity return, which is what the other lean tests fail to pin down.
    const leaning = [
      { t: 0.0, x: 0, y: 0, z: 0, yaw: 0, lean: 1 },
      { t: 0.035, x: 1, y: 0, z: 0, yaw: 0, lean: -1 },
    ]
    const result = frameAtElapsed(leaning, 0.0175)
    expect(result.x).toBeCloseTo(0.5)
    expect(result.lean).toBe(1)
  })

  it('does not adopt the later lean until its own tick is reached', () => {
    expect(frameAtElapsed(NATIVE, 1.4999).lean).toBe(1)
    expect(frameAtElapsed(NATIVE, 1.5).lean).toBe(-1)
  })

  it('holds rather than interpolating across a long gap between ticks', () => {
    // A channel dropping out leaves seconds between real ticks. Gliding a player across that
    // would invent a path, which is the artifact serving native frames exists to avoid.
    const sparse = [
      { t: 0.0, x: 0, y: 0, z: 0, yaw: 0, lean: 0, pitch: 0 },
      { t: 5.0, x: 100, y: 0, z: 0, yaw: 90, lean: 0, pitch: 40 },
    ]
    expect(frameAtElapsed(sparse, 2.5)).toBe(sparse[0])
  })

  it('still interpolates across an ordinary tick gap', () => {
    const dense = [
      { t: 0.0, x: 0, y: 0, z: 0, yaw: 0, lean: 0, pitch: 0 },
      { t: 0.035, x: 1, y: 0, z: 0, yaw: 0, lean: 0, pitch: 0 },
    ]
    expect(frameAtElapsed(dense, 0.0175).x).toBeCloseTo(0.5)
  })

  it('interpolates pitch, which is continuous unlike lean', () => {
    const p = [
      { t: 0.0, x: 0, y: 0, z: 0, yaw: 0, lean: 0, pitch: -10 },
      { t: 0.04, x: 0, y: 0, z: 0, yaw: 0, lean: 0, pitch: 10 },
    ]
    expect(frameAtElapsed(p, 0.02).pitch).toBeCloseTo(0)
  })

  it('keeps pitch null when the parse predates 0.4.3', () => {
    const p = [
      { t: 0.0, x: 0, y: 0, z: 0, yaw: 0, lean: 0, pitch: null },
      { t: 0.04, x: 0, y: 0, z: 0, yaw: 0, lean: 0, pitch: null },
    ]
    expect(frameAtElapsed(p, 0.02).pitch).toBeNull()
  })

  it('keeps lean null when the parse predates 0.4.2', () => {
    const noLean = [
      { t: 0.0, x: 0, y: 0, z: 0, yaw: 0, lean: null },
      { t: 0.04, x: 1, y: 0, z: 0, yaw: 0, lean: null },
    ]
    expect(frameAtElapsed(noLean, 0.02).lean).toBeNull()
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
