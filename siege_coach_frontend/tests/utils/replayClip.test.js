import { describe, it, expect } from 'vitest'
import {
  activeShots, clampElapsed, clipBounds, playFrom, shotClassNames, shotLine,
  SHOT_LINE_LIFETIME_S,
} from '../../src/utils/replayClip.js'

// Real calibration shape (mapCalibration.js), tuned so worldToMapPixel is the identity times
// 10 (1 m = 10 px) and calibrateYawDeg is a no-op, keeping the expected pixels checkable by
// hand while still exercising the real helpers.
const calibration = {
  rotationDeg: 0,
  scale: 10,
  offsetX: 0,
  offsetY: 0,
  mirror: false,
  coneCalibration: { mirror: false, offsetDeg: 0 },
}

describe('replayClip', () => {
  it('activeShots keeps shots fired within the lifetime before elapsed', () => {
    const shots = [{ t: 1.0 }, { t: 1.2 }, { t: 1.5 }]
    expect(activeShots(shots, 1.25).map((s) => s.t)).toEqual([1.2])
    expect(activeShots([{ t: 1.0 }], 1.0 + SHOT_LINE_LIFETIME_S + 0.01)).toEqual([])
    expect(activeShots([], 1.0)).toEqual([])
  })

  it('clampElapsed confines a time to the clip window', () => {
    const clip = { start_t: 10, end_t: 15 }
    expect(clampElapsed(9, clip)).toBe(10)
    expect(clampElapsed(12, clip)).toBe(12)
    expect(clampElapsed(99, clip)).toBe(15)
  })

  it('clipBounds covers both players over the window with padding and the viewport aspect', () => {
    const players = [
      { username: 'A', frames: [{ t: 10, x: 0, y: 0, z: 0, yaw: 0 }, { t: 15, x: 4, y: 0, z: 0, yaw: 0 }] },
      { username: 'B', frames: [{ t: 10, x: 10, y: 6, z: 0, yaw: 0 }, { t: 15, x: 10, y: 6, z: 0, yaw: 0 }] },
      { username: 'C', frames: [{ t: 10, x: 90, y: 90, z: 0, yaw: 0 }] },
    ]
    const eng = { killer: 'A', victim: 'B', clip: { start_t: 10, end_t: 15 } }
    const b = clipBounds(players, eng, calibration, 20)
    // players span x 0..10 m (0..100 px), y 0..6 m; padded by 20 px each side; C is ignored
    expect(b.x).toBeLessThanOrEqual(-20)
    expect(b.x + b.w).toBeGreaterThanOrEqual(120)
    expect(Math.abs(b.w / b.h - 1600 / 900)).toBeLessThan(0.01)
  })

  it('clipBounds floors the crop width so a point-blank fight cannot zoom past 3x', () => {
    const players = [
      { username: 'A', frames: [{ t: 10, x: 0, y: 0, z: 0, yaw: 0 }] },
      { username: 'B', frames: [{ t: 10, x: 1, y: 0, z: 0, yaw: 0 }] },
    ]
    const eng = { killer: 'A', victim: 'B', clip: { start_t: 10, end_t: 10 } }
    const b = clipBounds(players, eng, calibration, 20)
    // 1 m apart is 10 px plus 40 px of padding, well under the floor
    expect(b.w).toBeGreaterThanOrEqual(1600 / 3)
    expect(Math.abs(b.w / b.h - 1600 / 900)).toBeLessThan(0.01)
    // still centered on the pair (5 px, the midpoint of 0 and 10)
    expect(b.x + b.w / 2).toBeCloseTo(5, 6)
  })

  it('shotClassNames carries the side and the dimming of its own player', () => {
    expect(shotClassNames('attack', false)).toBe('replay-shot-line replay-shot-line-attack')
    expect(shotClassNames('defense', true))
      .toBe('replay-shot-line replay-shot-line-defense replay-token-dimmed')
  })

  it('playFrom restarts a finished clip from its start', () => {
    const clip = { start_t: 10, end_t: 15 }
    expect(playFrom(15, clip)).toBe(10)
    expect(playFrom(15.5, clip)).toBe(10)
    expect(playFrom(12, clip)).toBe(12)
    // no clip means the full round, which the round's own reset already handles
    expect(playFrom(12, null)).toBe(12)
  })

  it('shotLine runs from the origin along the yaw for range_m, or maxLen when range is null', () => {
    const l = shotLine({ x: 1, y: 2, yaw: 0, range_m: 3 }, calibration, 500)
    expect(l.x1).toBe(10); expect(l.y1).toBe(20)
    expect(Math.hypot(l.x2 - l.x1, l.y2 - l.y1)).toBeCloseTo(30, 3)
    const far = shotLine({ x: 0, y: 0, yaw: 90, range_m: null }, calibration, 500)
    expect(Math.hypot(far.x2 - far.x1, far.y2 - far.y1)).toBeCloseTo(500, 3)
  })
})
