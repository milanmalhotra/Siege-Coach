// src/vizFormat.js
export function prettyLabel(key) {
  return key.replaceAll('_', ' ').toUpperCase()
}

export function fmtNumber(n) {
  if (n === null || n === undefined) return '—'
  return n.toLocaleString('en-US')
}

export function kdRatio(kills, deaths) {
  const k = kills ?? 0
  if (!deaths) return k
  return Math.round((k / deaths) * 100) / 100
}

// Round clock. rec-parser's time_in_seconds is a countdown remaining-time value, so this is
// the clock a viewer would have seen on screen, not an elapsed-time stamp.
export function fmtClock(seconds) {
  if (typeof seconds !== 'number' || Number.isNaN(seconds)) return '—'
  const whole = Math.max(0, Math.floor(seconds))
  const mins = Math.floor(whole / 60)
  return `${mins}:${String(whole % 60).padStart(2, '0')}`
}
