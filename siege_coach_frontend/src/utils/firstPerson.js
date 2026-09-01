import { frameAtElapsed, isDead } from './replayPlayback.js'
import { SHOT_LINE_LIFETIME_S } from './replayClip.js'
import {
  calibrationFor, classifyVisibility, floorFor, maskFor, worldCrossings,
} from './lineOfSight.js'

export const FPV_FOV_DEG = 90
export const BODY_HEIGHT_M = 1.8
export const BODY_WIDTH_M = 0.6
export const FPV_MAX_RANGE_M = 60
// Camera/eye height above a player's frame z (the parser's trace-root height). Mirrors
// EYE_HEIGHT_M in siege_coach_backend/domain/engagement_facts.py; keep the two in sync.
export const EYE_HEIGHT_M = 1.18
// Roughly one Siege floor. A standalone heuristic threshold, not derived from per-map floor
// calibration data (this file has none).
export const FLOOR_GAP_M = 3.0
// Lateral distance the camera sits from the character root while leaning. Measured, not
// chosen: across 15,751 shot rays a shot's own origin sits +0.222m (right lean) / -0.211m
// (left lean) from the root, perpendicular to aim, and ~0 centered. See issue #353.
export const LEAN_LATERAL_M = 0.22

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

export function projectDeg(relYawDeg, relPitchDeg, width, height) {
  const pxPerDeg = width / FPV_FOV_DEG
  return { x: width / 2 + relYawDeg * pxPerDeg, y: height / 2 - relPitchDeg * pxPerDeg }
}

export function visibleTargets(focal, others, elapsedS, width, height, options = {}) {
  const cam = frameAtElapsed(focal.frames, elapsedS)
  if (!cam || cam.yaw == null) return []
  // Bearing and range are taken from the eye, not the root, so a lean moves the view.
  const eye = cameraPosition(cam)
  const camEyeZ = cam.z + EYE_HEIGHT_M
  // Target elevations below are world angles, while projectDeg measures from the camera's own
  // aim, so the camera's pitch has to come off them. Parses before r6-rec-parser 0.4.3 carry
  // no pitch; treating that as level reproduces the previous behavior exactly.
  const camPitch = cam.pitch ?? 0
  const { mapName = null, victimUsername = null } = options
  const calibration = calibrationFor(mapName)
  const camFloor = floorFor(calibration, cam.z)
  const camMask = maskFor(mapName, camFloor)
  const pxPerDeg = width / FPV_FOV_DEG
  const out = []
  for (const p of others) {
    const fr = frameAtElapsed(p.frames, elapsedS)
    if (!fr) continue
    const distance = groundDistance(eye, fr)
    if (distance > FPV_MAX_RANGE_M) continue
    const wDeg = angularSizeDeg(BODY_WIDTH_M, distance)
    const rel = relativeDeg(cam.yaw, bearingDeg(eye, fr))
    if (Math.abs(rel) > FPV_FOV_DEG / 2 + wDeg / 2) continue

    // A non-hit shot that came up short of this target, within this same recency window, means
    // a wall or floor cut the ray before it reached them: drop the target rather than draw it
    // through cover. A hit ray is excluded outright: it reached them by definition, whatever
    // range_m says once they've since moved.
    let recentShot = null
    for (const s of focal.shots ?? []) {
      if (
        s.t <= elapsedS && s.t > elapsedS - SHOT_LINE_LIFETIME_S &&
        s.range_m != null && s.hit !== true && s.target?.player &&
        s.target.player.toLowerCase() === p.username.toLowerCase() &&
        (recentShot === null || s.t > recentShot.t)
      ) recentShot = s
    }
    if (recentShot && recentShot.range_m < distance - 0.5) continue

    const dzFeet = fr.z - camEyeZ
    const dzHead = fr.z + BODY_HEIGHT_M - camEyeZ
    const pitchFeet = toDeg(Math.atan2(dzFeet, distance))
    const pitchHead = toDeg(Math.atan2(dzHead, distance))
    const feetPoint = projectDeg(rel, pitchFeet - camPitch, width, height)
    const headPoint = projectDeg(rel, pitchHead - camPitch, width, height)
    // Cumulative, not a recency window: once a bullet has reached them the panel has proof
    // the line existed, and that does not expire while the clip plays on.
    const hitByFocal = (focal.shots ?? []).some((s) => (
      s.hit === true && s.t <= elapsedS
      && s.target?.player?.toLowerCase() === p.username.toLowerCase()
    ))
    const targetFloor = floorFor(calibration, fr.z)
    const sameFloor = !!camFloor && !!targetFloor && camFloor.id === targetFloor.id
    const visibility = classifyVisibility({
      hitByFocal,
      isEngagementVictim: !!victimUsername
        && victimUsername.toLowerCase() === p.username.toLowerCase(),
      calibrated: !!calibration && !!camMask,
      sameFloor,
      crossings: sameFloor ? worldCrossings(eye, fr, mapName, calibration, camMask) : null,
    })

    out.push({
      username: p.username, side: p.side, distance, dead: isDead(p.death, elapsedS), visibility,
      x: feetPoint.x, y: (feetPoint.y + headPoint.y) / 2, w: wDeg * pxPerDeg,
      h: Math.abs(feetPoint.y - headPoint.y),
      dimmed: Math.abs(fr.z - cam.z) > FLOOR_GAP_M,
    })
  }
  return out.sort((a, b) => b.distance - a.distance)
}

export function crosshairDots(focalShots, elapsedS, cameraYaw, cameraPitch, width, height) {
  return (focalShots ?? [])
    .filter((s) => s.t <= elapsedS && s.t > elapsedS - SHOT_LINE_LIFETIME_S && s.yaw != null)
    .map((s) => ({
      ...projectDeg(relativeDeg(cameraYaw, s.yaw), (s.pitch ?? 0) - (cameraPitch ?? 0), width, height),
      hit: s.hit === true,
    }))
}

// The camera's ground position for a frame: the character root, shifted sideways when leaning.
// The root is the pivot, not the head, so a leaning player's eye is about LEAN_LATERAL_M off it
// -- enough to move a target several degrees on screen at typical engagement range. Only the
// lateral term is applied: the same measurement shows a forward offset too, but that is read
// off shot rays, whose origin is the muzzle rather than the eye.
export function cameraPosition(frame) {
  if (!frame.lean || frame.yaw == null) return { x: frame.x, y: frame.y }
  const theta = ((frame.yaw + 90) * Math.PI) / 180
  return {
    x: frame.x + frame.lean * LEAN_LATERAL_M * Math.sin(theta),
    y: frame.y - frame.lean * LEAN_LATERAL_M * Math.cos(theta),
  }
}
