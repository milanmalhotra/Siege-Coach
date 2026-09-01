// Shortest-path angular interpolation (degrees), normalized to [0, 360): crossing the 0/360
// boundary interpolates the short way (e.g. 350 -> 10 turns through 0/360, a 20 degree turn,
// not the long way around through 180).
function lerpAngleDeg(a, b, f) {
  const diff = (((b - a + 180) % 360) + 360) % 360 - 180
  return ((a + diff * f) % 360 + 360) % 360
}

// Ticks are usually about 0.035s apart, but a channel dropping out can leave seconds between
// them, up to 86s in the local data. Interpolating across one of those would glide a player
// along a path they never walked, so anything wider is held instead. Matches r6-rec-parser's
// own resample_trace() gap-hold threshold.
const GAP_HOLD_S = 0.15

// Frames land on the recording's own tick timestamps, which are not evenly spaced, so the
// bracketing pair is found by binary search rather than by dividing through a fixed step.
// Snapping to the nearest frame would make playback choppy at 60fps, so position and yaw
// interpolate for display; lean is categorical and is held, never blended.
export function frameAtElapsed(frames, elapsedS) {
  if (!frames || !frames.length) return null
  if (elapsedS <= frames[0].t) return frames[0]
  const last = frames[frames.length - 1]
  if (elapsedS >= last.t) return last
  let lo = 0
  let hi = frames.length - 1
  while (hi - lo > 1) {
    const mid = (lo + hi) >> 1
    if (frames[mid].t <= elapsedS) lo = mid
    else hi = mid
  }
  const a = frames[lo]
  const b = frames[hi]
  const span = b.t - a.t
  const f = span > 0 ? (elapsedS - a.t) / span : 0
  if (f === 0 || span > GAP_HOLD_S) return a
  let yaw
  if (a.yaw == null) yaw = b.yaw ?? null
  else if (b.yaw == null) yaw = a.yaw
  else yaw = lerpAngleDeg(a.yaw, b.yaw, f)
  // Pitch is continuous and does not wrap, so it interpolates linearly. Lean is categorical
  // and is held instead: a value between a left and a right lean is not a state a player had.
  let pitch
  if (a.pitch == null) pitch = b.pitch ?? null
  else if (b.pitch == null) pitch = a.pitch
  else pitch = a.pitch + (b.pitch - a.pitch) * f
  return {
    t: elapsedS,
    x: a.x + (b.x - a.x) * f,
    y: a.y + (b.y - a.y) * f,
    z: a.z + (b.z - a.z) * f,
    yaw,
    pitch,
    lean: a.lean ?? null,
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
