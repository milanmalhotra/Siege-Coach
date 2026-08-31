import { describe, it, expect } from 'vitest'
import {
  BODY_HEIGHT_M, FLOOR_GAP_M, LEAN_LATERAL_M, angularSizeDeg, bearingDeg, cameraPosition,
  crosshairDots, projectDeg, relativeDeg, visibleTargets,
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

  it('a camera pitched up moves a level target down the panel', () => {
    // The target stands at the camera's own height, so a level camera puts it on the horizon.
    // Pitching 20 degrees up leaves it 20 degrees below the aim point.
    const level = player('Me', [{ t: 10, x: 0, y: 0, z: 0, yaw: 0, pitch: 0 }])
    const up = player('Me', [{ t: 10, x: 0, y: 0, z: 0, yaw: 0, pitch: 20 }])
    const target = player('T', [f(0, 10, 180)], 'defense')
    const a = visibleTargets(level, [target], 10, 900, 500)[0]
    const b = visibleTargets(up, [target], 10, 900, 500)[0]
    expect(b.y - a.y).toBeCloseTo(20 * (900 / 90), 1)
  })

  it('a parse with no pitch projects exactly as a level camera', () => {
    const noPitch = player('Me', [f(0, 0, 0)])
    const level = player('Me', [{ t: 10, x: 0, y: 0, z: 0, yaw: 0, pitch: 0 }])
    const target = player('T', [f(0, 10, 180)], 'defense')
    const a = visibleTargets(noPitch, [target], 10, 900, 500)[0]
    const b = visibleTargets(level, [target], 10, 900, 500)[0]
    expect(a.y).toBeCloseTo(b.y, 6)
  })

  it('crosshairDots measures a shot against the camera pitch, not against level', () => {
    const shots = [{ t: 10, yaw: 0, pitch: 10, hit: true }]
    // Camera aimed exactly where the shot went: the dot lands on the crosshair.
    expect(crosshairDots(shots, 10, 0, 10, 900, 500)[0].y).toBeCloseTo(250)
    // Level camera: the same shot reads as 10 degrees above the aim point.
    expect(crosshairDots(shots, 10, 0, 0, 900, 500)[0].y).toBeLessThan(250)
  })

  it('crosshairDots projects recent shots relative to the camera and carries the hit flag', () => {
    const shots = [{ t: 9.9, yaw: 5, pitch: 2, hit: true }, { t: 9.0, yaw: 0, pitch: 0, hit: false }]
    const dots = crosshairDots(shots, 10.0, 0, 0, 900, 500)
    expect(dots).toHaveLength(1)
    expect(dots[0].hit).toBe(true)
    expect(dots[0].x).toBeLessThan(450)     // yaw +5 in world is left of center
    expect(dots[0].y).toBeLessThan(250)
  })


  // Measured across 15,751 real shot rays: a shot's own origin sits ~0.22m to the shooter's
  // right when leaning right and ~0.21m left when leaning left, with centered stance at zero.
  it('cameraPosition leaves a centered player on their root position', () => {
    const cam = cameraPosition({ x: 5, y: 7, z: 0, yaw: 0, lean: 0 })
    expect(cam.x).toBeCloseTo(5, 6)
    expect(cam.y).toBeCloseTo(7, 6)
  })

  it('cameraPosition leaves a pre-0.4.2 frame with no lean on its root position', () => {
    const cam = cameraPosition({ x: 5, y: 7, z: 0, yaw: 0, lean: null })
    expect(cam.x).toBeCloseTo(5, 6)
    expect(cam.y).toBeCloseTo(7, 6)
  })

  it('cameraPosition cannot place a lean with no yaw, so it holds the root position', () => {
    const cam = cameraPosition({ x: 5, y: 7, z: 0, yaw: null, lean: 1 })
    expect(cam.x).toBeCloseTo(5, 6)
    expect(cam.y).toBeCloseTo(7, 6)
  })

  it('cameraPosition shifts a right lean to the shooter right of their facing', () => {
    // yaw 0 faces +y (bearingDeg's convention), so the shooter's right is +x.
    const cam = cameraPosition({ x: 0, y: 0, z: 0, yaw: 0, lean: 1 })
    expect(cam.x).toBeCloseTo(LEAN_LATERAL_M, 6)
    expect(cam.y).toBeCloseTo(0, 6)
  })

  it('cameraPosition shifts a left lean the opposite way by the same distance', () => {
    const right = cameraPosition({ x: 0, y: 0, z: 0, yaw: 0, lean: 1 })
    const left = cameraPosition({ x: 0, y: 0, z: 0, yaw: 0, lean: -1 })
    expect(left.x).toBeCloseTo(-right.x, 6)
    expect(left.y).toBeCloseTo(-right.y, 6)
  })

  it('cameraPosition keeps the lean shift perpendicular to facing as yaw turns', () => {
    // yaw 90 faces -x, so the shooter's right is +y.
    const cam = cameraPosition({ x: 0, y: 0, z: 0, yaw: 90, lean: 1 })
    expect(cam.x).toBeCloseTo(0, 6)
    expect(cam.y).toBeCloseTo(LEAN_LATERAL_M, 6)
  })


  it('visibleTargets shifts a target off-center when the viewer leans, and not when centered', () => {
    // Viewer at the origin facing +y (yaw 0); target 10m directly ahead.
    const target = player('Bandit', [{ t: 10, x: 0, y: 10, z: 0, yaw: 0, lean: 0 }], 'defense')
    const viewerAt = (lean) => player('Ace', [{ t: 10, x: 0, y: 0, z: 0, yaw: 0, lean }], 'attack')

    const centered = visibleTargets(viewerAt(0), [target], 10, 900, 500)[0]
    const leaningRight = visibleTargets(viewerAt(1), [target], 10, 900, 500)[0]
    const leaningLeft = visibleTargets(viewerAt(-1), [target], 10, 900, 500)[0]

    expect(centered.x).toBeCloseTo(450, 6)
    // Leaning right slides the world left on screen, and left-lean mirrors it.
    expect(leaningRight.x).toBeLessThan(centered.x)
    expect(leaningLeft.x).toBeGreaterThan(centered.x)
    expect(centered.x - leaningRight.x).toBeCloseTo(leaningLeft.x - centered.x, 6)
  })


  // #354: the panel must never hide someone a bullet demonstrably reached, whatever the
  // pristine blueprint says about the wall it went through.
  it('visibleTargets marks the engagement victim visible regardless of geometry', () => {
    const victim = player('kr_rxct', [{ t: 10, x: 0, y: 10, z: 0, yaw: 0, lean: 0 }], 'attack')
    const focal = player('CDAWG0416', [{ t: 10, x: 0, y: 0, z: 0, yaw: 0, lean: 0 }], 'defense')
    const out = visibleTargets(focal, [victim], 10, 900, 500, { victimUsername: 'kr_rxct' })
    expect(out[0].visibility).toBe('visible')
  })

  it('visibleTargets marks a target the focal player already hit visible', () => {
    const other = player('Mnks.', [{ t: 10, x: 0, y: 10, z: 0, yaw: 0, lean: 0 }], 'attack')
    const focal = player('CDAWG0416', [{ t: 10, x: 0, y: 0, z: 0, yaw: 0, lean: 0 }], 'defense',
      [{ t: 9, x: 0, y: 0, z: 0, yaw: 0, pitch: 0, hit: true, target: { player: 'Mnks.' } }])
    const out = visibleTargets(focal, [other], 10, 900, 500, {})
    expect(out[0].visibility).toBe('visible')
  })

  it('visibleTargets reports uncertain when no blueprint mask is available', () => {
    const other = player('Mnks.', [{ t: 10, x: 0, y: 10, z: 0, yaw: 0, lean: 0 }], 'attack')
    const focal = player('CDAWG0416', [{ t: 10, x: 0, y: 0, z: 0, yaw: 0, lean: 0 }], 'defense')
    const out = visibleTargets(focal, [other], 10, 900, 500, { mapName: 'Kafe' })
    expect(out[0].visibility).toBe('uncertain')
  })

})
