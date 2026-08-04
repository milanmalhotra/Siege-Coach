// Frames are resampled server-side at a fixed rate (5 Hz), so a direct index-by-elapsed-time
// lookup is exact -- no interpolation needed on the frontend.
export function frameAtElapsed(frames, elapsedS) {
  if (!frames || !frames.length) return null
  if (elapsedS <= frames[0].t) return frames[0]
  const last = frames[frames.length - 1]
  if (elapsedS >= last.t) return last
  const step = frames[1].t - frames[0].t
  const index = Math.round((elapsedS - frames[0].t) / step)
  return frames[Math.min(Math.max(index, 0), frames.length - 1)]
}

export function isDead(death, elapsedS) {
  return !!death && elapsedS >= death.t
}
