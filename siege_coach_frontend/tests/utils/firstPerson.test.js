import { describe, it, expect } from 'vitest'
import {
  FPV_FOV_DEG, BODY_HEIGHT_M, angularSizeDeg, bearingDeg, cameraPitchDeg, crosshairDots,
  projectDeg, relativeDeg, visibleTargets,
} from '../../src/utils/firstPerson.js'

const f = (x, y, yaw = 0, t = 10) => ({ t, x, y, z: 0, yaw })
const player = (username, frames, side = 'attack', shots = []) => ({ username, side, frames, shots, death: null })

describe('firstPerson', () => {
  it('bearingDeg is atan2 in degrees, normalized to [0, 360)', () => {
    expect(bearingDeg(f(0, 0), f(10, 0))).toBe(0)
    expect(bearingDeg(f(0, 0), f(0, 10))).toBe(90)
    expect(bearingDeg(f(0, 0), f(-10, 0))).toBe(180)
    expect(bearingDeg(f(0, 0), f(0, -10))).toBe(270)
  })

  it('relativeDeg puts a target at a larger world bearing on the left of screen', () => {
    expect(relativeDeg(0, 30)).toBe(-30)
    expect(relativeDeg(0, 330)).toBe(30)
    expect(relativeDeg(350, 10)).toBe(-20)
    expect(relativeDeg(0, 180)).toBe(-180)
  })

  it('angularSizeDeg: 1.8 m at 10 m is about 10.3 degrees', () => {
    expect(angularSizeDeg(BODY_HEIGHT_M, 10)).toBeCloseTo(10.29, 1)
    expect(angularSizeDeg(BODY_HEIGHT_M, 0)).toBeCloseTo(angularSizeDeg(BODY_HEIGHT_M, 0.1), 5)
  })

  it('cameraPitchDeg follows the latest recent shot, else 0', () => {
    const shots = [{ t: 9.0, pitch: -3 }, { t: 9.8, pitch: 4 }]
    expect(cameraPitchDeg(shots, 10.0)).toBe(4)
    expect(cameraPitchDeg(shots, 9.5)).toBe(-3)
    expect(cameraPitchDeg(shots, 12.0)).toBe(0)
    expect(cameraPitchDeg([], 10)).toBe(0)
  })

  it('projectDeg maps degrees to pixels around the panel center, pitch up is up', () => {
    const p = projectDeg(45, 0, 900, 500)
    expect(p.x).toBe(900)          // right edge at half the field of view
    expect(p.y).toBe(250)
    expect(projectDeg(0, 10, 900, 500).y).toBeLessThan(250)
  })

  it('visibleTargets culls behind and beyond range, sizes by distance, sorts far to near', () => {
    const me = player('Me', [f(0, 0, 0)])
    const near = player('Near', [f(10, 0, 180)], 'defense')
    const far = player('Far', [f(30, 5, 180)], 'defense')
    const behind = player('Behind', [f(-10, 0, 0)], 'defense')
    const tooFar = player('TooFar', [f(80, 0, 0)], 'defense')
    const out = visibleTargets(me, [near, far, behind, tooFar], 10, 900, 500)
    expect(out.map((t) => t.username)).toEqual(['Far', 'Near'])
    expect(out[1].h).toBeGreaterThan(out[0].h)
    expect(out[1].x).toBeCloseTo(450, 0)
    expect(out[1].distance).toBeCloseTo(10, 3)
  })

  it('visibleTargets keeps a target that is partly inside the field of view edge', () => {
    const me = player('Me', [f(0, 0, 0)])
    const edge = player('Edge', [f(10 * Math.cos(Math.PI / 4), -10 * Math.sin(Math.PI / 4), 0)])   // bearing 315: 45 degrees right
    expect(visibleTargets(me, [edge], 10, 900, 500).map((t) => t.username)).toEqual(['Edge'])
  })

  it('crosshairDots projects recent shots relative to the camera and carries the hit flag', () => {
    const shots = [{ t: 9.9, yaw: 5, pitch: 2, hit: true }, { t: 9.0, yaw: 0, pitch: 0, hit: false }]
    const dots = crosshairDots(shots, 10.0, 0, 0, 900, 500)
    expect(dots).toHaveLength(1)
    expect(dots[0].hit).toBe(true)
    expect(dots[0].x).toBeLessThan(450)     // yaw +5 in world is left of center
    expect(dots[0].y).toBeLessThan(250)
  })
})
