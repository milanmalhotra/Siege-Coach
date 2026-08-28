import { frameAtElapsed, isDead } from './replayPlayback.js'
import { SHOT_LINE_LIFETIME_S } from './replayClip.js'

export const FPV_FOV_DEG = 90
export const BODY_HEIGHT_M = 1.8
export const BODY_WIDTH_M = 0.6
export const FPV_PITCH_HOLD_S = 1.0
export const FPV_MAX_RANGE_M = 60

const wrap = (d) => ((d + 180) % 360 + 360) % 360 - 180
const toDeg = (r) => (r * 180) / Math.PI

// Returns yaw space, not atan2 space. Frames and shot rays carry the game's yaw, which sits a
// quarter turn off atan2: across every bullet that landed on a named player, that player's
// atan2 bearing is the bullet's yaw plus 90.
export function bearingDeg(from, to) {
  return (toDeg(Math.atan2(to.y - from.y, to.x - from.x)) - 90 + 360) % 360
}

// World yaw grows counterclockwise, so a larger bearing sits to the camera's left; screen x
// grows to the right, hence the sign flip. A target directly behind stays at -180 rather
// than flipping to +180.
export function relativeDeg(cameraDeg, targetDeg) {
  const d = wrap(targetDeg - cameraDeg)
  return d === -180 ? -180 : -d
}

export function groundDistance(a, b) {
  return Math.hypot(b.x - a.x, b.y - a.y)
}

export function angularSizeDeg(meters, distance) {
  const d = Math.max(distance, 0.1)
  return toDeg(2 * Math.atan(meters / (2 * d)))
}

export function cameraPitchDeg(shots, elapsedS) {
  let best = null
  for (const s of shots ?? []) {
    if (s.t <= elapsedS && s.t > elapsedS - FPV_PITCH_HOLD_S && (best === null || s.t > best.t)) best = s
  }
  return best ? (best.pitch ?? 0) : 0
}

export function projectDeg(relYawDeg, relPitchDeg, width, height) {
  const pxPerDeg = width / FPV_FOV_DEG
  return { x: width / 2 + relYawDeg * pxPerDeg, y: height / 2 - relPitchDeg * pxPerDeg }
}

export function visibleTargets(focal, others, elapsedS, width, height) {
  const cam = frameAtElapsed(focal.frames, elapsedS)
  if (!cam || cam.yaw == null) return []
  const camPitch = cameraPitchDeg(focal.shots, elapsedS)
  const pxPerDeg = width / FPV_FOV_DEG
  const out = []
  for (const p of others) {
    const fr = frameAtElapsed(p.frames, elapsedS)
    if (!fr) continue
    const distance = groundDistance(cam, fr)
    if (distance > FPV_MAX_RANGE_M) continue
    const wDeg = angularSizeDeg(BODY_WIDTH_M, distance)
    const hDeg = angularSizeDeg(BODY_HEIGHT_M, distance)
    const rel = relativeDeg(cam.yaw, bearingDeg(cam, fr))
    if (Math.abs(rel) > FPV_FOV_DEG / 2 + wDeg / 2) continue
    // Feet on the camera's horizon at pitch 0; the box rises half a body from there.
    const center = projectDeg(rel, -camPitch + hDeg / 2, width, height)
    out.push({
      username: p.username, side: p.side, distance, dead: isDead(p.death, elapsedS),
      x: center.x, y: center.y, w: wDeg * pxPerDeg, h: hDeg * pxPerDeg,
    })
  }
  return out.sort((a, b) => b.distance - a.distance)
}

export function crosshairDots(focalShots, elapsedS, cameraYaw, cameraPitch, width, height) {
  return (focalShots ?? [])
    .filter((s) => s.t <= elapsedS && s.t > elapsedS - SHOT_LINE_LIFETIME_S && s.yaw != null)
    .map((s) => ({ ...projectDeg(relativeDeg(cameraYaw, s.yaw), (s.pitch ?? 0) - cameraPitch, width, height), hit: s.hit === true }))
}
