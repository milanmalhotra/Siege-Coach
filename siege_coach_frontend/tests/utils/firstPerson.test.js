import { describe, it, expect } from 'vitest'
import {
  BODY_HEIGHT_M, FLOOR_GAP_M, angularSizeDeg, bearingDeg, crosshairDots,
  projectDeg, relativeDeg, visibleTargets,
} from '../../src/utils/firstPerson.js'

const f = (x, y, yaw = 0, t = 10, z = 0) => ({ t, x, y, z, yaw })
const player = (username, frames, side = 'attack', shots = []) => ({ username, side, frames, shots, death: null })

describe('firstPerson', () => {
  it('bearingDeg reports the game yaw convention, a quarter turn off atan2', () => {
    expect(bearingDeg(f(0, 0), f(0, 10))).toBe(0)
    expect(bearingDeg(f(0, 0), f(-10, 0))).toBe(90)
    expect(bearingDeg(f(0, 0), f(0, -10))).toBe(180)
    expect(bearingDeg(f(0, 0), f(10, 0))).toBe(270)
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

  it('projectDeg maps degrees to pixels around the panel center, pitch up is up', () => {
    const p = projectDeg(45, 0, 900, 500)
    expect(p.x).toBe(900)          // right edge at half the field of view
    expect(p.y).toBe(250)
    expect(projectDeg(0, 10, 900, 500).y).toBeLessThan(250)
  })

  it('visibleTargets culls behind and beyond range, sizes by distance, sorts far to near', () => {
    const me = player('Me', [f(0, 0, 0)])
    const near = player('Near', [f(0, 10, 180)], 'defense')
    const far = player('Far', [f(5, 30, 180)], 'defense')
    const behind = player('Behind', [f(0, -10, 0)], 'defense')
    const tooFar = player('TooFar', [f(0, 80, 0)], 'defense')
    const out = visibleTargets(me, [near, far, behind, tooFar], 10, 900, 500)
    expect(out.map((t) => t.username)).toEqual(['Far', 'Near'])
    expect(out[1].h).toBeGreaterThan(out[0].h)
    expect(out[1].x).toBeCloseTo(450, 0)
    expect(out[1].distance).toBeCloseTo(10, 3)
  })

  it('visibleTargets keeps a target that is partly inside the field of view edge', () => {
    const me = player('Me', [f(0, 0, 0)])
    const edge = player('Edge', [f(10 * Math.SQRT1_2, 10 * Math.SQRT1_2, 0)])   // bearing 315: 45 degrees right
    expect(visibleTargets(me, [edge], 10, 900, 500).map((t) => t.username)).toEqual(['Edge'])
  })

  it('visibleTargets draws a target below the camera below the horizon', () => {
    const me = player('Me', [f(0, 0, 0)])
    const below = player('Below', [f(0, 5, 0, 10, -3)], 'defense')   // 3 m below, 5 m ground distance
    const out = visibleTargets(me, [below], 10, 900, 500)
    expect(out).toHaveLength(1)
    expect(out[0].y).toBeGreaterThan(250)   // pitch is negative, so y sits below the panel center
  })

  it('visibleTargets flags a target more than one floor away as dimmed', () => {
    const me = player('Me', [f(0, 0, 0)])
    const upstairs = player('Upstairs', [f(0, 5, 0, 10, FLOOR_GAP_M + 1)], 'defense')
    const out = visibleTargets(me, [upstairs], 10, 900, 500)
    expect(out).toHaveLength(1)
    expect(out[0].dimmed).toBe(true)
  })

  it('visibleTargets culls a target whose most recent shot at them fell short', () => {
    const shortShot = { t: 9.9, target: { player: 'Wall' }, range_m: 3 }
    const me = player('Me', [f(0, 0, 0)], 'attack', [shortShot])
    const wall = player('Wall', [f(0, 10, 180)], 'defense')   // 10 m away, but the ray only reached 3 m
    expect(visibleTargets(me, [wall], 10, 900, 500)).toEqual([])
  })

  it('visibleTargets never culls on a hit ray, even if range_m reads short of their current distance', () => {
    const hitShot = { t: 9.9, target: { player: 'Target' }, range_m: 3, hit: true }
    const me = player('Me', [f(0, 0, 0)], 'attack', [hitShot])
    const target = player('Target', [f(0, 10, 180)], 'defense')   // moved to 10 m since the hit landed
    const out = visibleTargets(me, [target], 10, 900, 500)
    expect(out).toHaveLength(1)
  })

  it('crosshairDots projects recent shots relative to the camera and carries the hit flag', () => {
    const shots = [{ t: 9.9, yaw: 5, pitch: 2, hit: true }, { t: 9.0, yaw: 0, pitch: 0, hit: false }]
    const dots = crosshairDots(shots, 10.0, 0, 900, 500)
    expect(dots).toHaveLength(1)
    expect(dots[0].hit).toBe(true)
    expect(dots[0].x).toBeLessThan(450)     // yaw +5 in world is left of center
    expect(dots[0].y).toBeLessThan(250)
  })
})
