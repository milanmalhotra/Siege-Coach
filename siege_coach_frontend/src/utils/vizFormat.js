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

// Relative "how long ago" phrasing for a match's played_at timestamp -- Today/Yesterday/N days
// ago for anything recent, falling back to a plain date once "N days ago" stops being a useful
// summary. Returns null (not a dash) on missing/unparseable input, so the caller's tile()
// helper omits the tile entirely rather than rendering a meaningless placeholder.
export function fmtDaysAgo(isoString) {
  if (!isoString) return null
  const played = new Date(isoString)
  if (Number.isNaN(played.getTime())) return null
  const startOfDay = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate())
  const days = Math.round((startOfDay(new Date()) - startOfDay(played)) / 86400000)
  if (days <= 0) return 'Today'
  if (days === 1) return 'Yesterday'
  if (days < 30) return `${days} days ago`
  return played.toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' })
}

// Approximate match length -- "N min" under an hour, "Hh Mm" beyond it. null (not a dash) on
// missing input, matching fmtDaysAgo's tile-omission convention.
export function fmtDuration(minutes) {
  if (minutes === null || minutes === undefined) return null
  const total = Math.round(minutes)
  if (total < 60) return `${total} min`
  const h = Math.floor(total / 60)
  const m = total % 60
  return `${h}h ${m}m`
}
