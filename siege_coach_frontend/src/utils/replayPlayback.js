// Frames are resampled server-side at a fixed rate (5 Hz). Snapping to the nearest frame
// makes playback choppy at 60fps -- the same frame would render for ~12 consecutive redraws
// before jumping to the next -- so position linearly interpolates between the two bracketing
// frames instead. Yaw does NOT interpolate: it's held from the earlier frame, matching how
// facing data is itself sampled server-side (sparse, hold-last-value, never invented between
// real samples).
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
  return {
    t: elapsedS,
    x: a.x + (b.x - a.x) * f,
    y: a.y + (b.y - a.y) * f,
    z: a.z + (b.z - a.z) * f,
    yaw: a.yaw,
  }
}

export function isDead(death, elapsedS) {
  return !!death && elapsedS >= death.t
}
