// Shortest-path angular interpolation (degrees), normalized to [0, 360): crossing the 0/360
// boundary interpolates the short way (e.g. 350 -> 10 turns through 0/360, a 20 degree turn,
// not the long way around through 180).
function lerpAngleDeg(a, b, f) {
  const diff = (((b - a + 180) % 360) + 360) % 360 - 180
  return ((a + diff * f) % 360 + 360) % 360
}

// Frames are resampled server-side at a fixed rate (20 Hz). Snapping to the nearest frame
// makes playback choppy at 60fps -- the same frame would render for ~3 consecutive redraws
// before jumping to the next -- so both position and yaw linearly interpolate between the
// two bracketing frames (yaw via the shortest angular path) instead of snapping.
export function frameAtElapsed(frames, elapsedS) {
  if (!frames || !frames.length) return null
  if (elapsedS <= frames[0].t) return frames[0]
  const last = frames[frames.length - 1]
  if (elapsedS >= last.t) return last
  const step = frames[1].t - frames[0].t
  const rawIndex = (elapsedS - frames[0].t) / step
  const i0 = Math.min(Math.max(Math.floor(rawIndex), 0), frames.length - 1)
  const i1 = Math.min(i0 + 1, frames.length - 1)
  const a = frames[i0]
  const b = frames[i1]
  const f = rawIndex - i0
  if (a === b || f === 0) return a
  let yaw
  if (a.yaw == null) yaw = b.yaw ?? null
  else if (b.yaw == null) yaw = a.yaw
  else yaw = lerpAngleDeg(a.yaw, b.yaw, f)
  return {
    t: elapsedS,
    x: a.x + (b.x - a.x) * f,
    y: a.y + (b.y - a.y) * f,
    z: a.z + (b.z - a.z) * f,
    yaw,
  }
}

export function isDead(death, elapsedS) {
  return !!death && elapsedS >= death.t
}

// shotTimes holds individual trigger-pull moments, not a continuous firing state -- true for
// FIRING_WINDOW_S after each one, so a single shot gives a brief pulse and a burst/full-auto
// (successive shots closer together than the window) reads as continuous fire.
const FIRING_WINDOW_S = 0.18

export function isFiring(shotTimes, elapsedS) {
  if (!shotTimes || !shotTimes.length) return false
  return shotTimes.some((t) => elapsedS >= t && elapsedS < t + FIRING_WINDOW_S)
}
