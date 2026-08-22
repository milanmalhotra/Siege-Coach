// src/vizFormat.js

// Fields whose de-underscored name is not what a player would recognize. Only the two win
// rates so far: an operator row carries both and they disagree, so each label has to name its
// denominator in the same words the prose uses.
const LABEL_OVERRIDES = {
  round_win_percent: 'ROUND WIN RATE',
  match_win_percent: 'MATCH WIN RATE',
}

export function prettyLabel(key) {
  return LABEL_OVERRIDES[key] ?? key.replaceAll('_', ' ').toUpperCase()
}

export function fmtNumber(n) {
  if (n === null || n === undefined) return '—'
  return n.toLocaleString('en-US')
}

// Shared table-cell formatter (issue #145): a raw 0.71 next to a raw 21.4 in the same panel
// forces the player to mentally normalize two different unit conventions. Formats by
// column-name convention rather than per-cell, since deciding "is this rate column
// fractional?" needs every value in the column, not just this one.
//
// Deliberately excludes `_ratio` (kd_ratio is a real ratio like 1.5, not a percentage --
// treating it as one would show "150%", actively wrong) even though this codebase's other
// _rate/_ratio columns are usually percentages; only `_pct` and `_rate` get the % treatment.
// Both suffixes appear across real field names in this codebase -- headshot_pct
// (replay-derived) and headshot_percent (live API) name the same concept differently.
const PCT_SUFFIX = /_(pct|percent)$/
const RATE_SUFFIX = /_rate$/

function round2(n) {
  return Math.round(n * 100) / 100
}

export function fmtCell(key, value, columnValues) {
  if (value === null || value === undefined) return '—'
  if (typeof value !== 'number') return String(value)
  if (PCT_SUFFIX.test(key)) return `${round2(value)}%`
  if (RATE_SUFFIX.test(key)) {
    // This app's own convention (api-contract.md) is 0-100 for every win-rate field, but a
    // raw SQL-generated rate column (e.g. AVG(boolean)) can violate that and come back 0-1.
    // Whole-column decision: every non-null value must be within [0, 1] to trigger a
    // rescale, so one already-0-100-scale row is enough to prove the column isn't
    // fractional and leave a coincidental 0 elsewhere in it alone.
    const numeric = columnValues.filter((v) => typeof v === 'number')
    const looksFractional = numeric.length > 0 && numeric.every((v) => v >= 0 && v <= 1)
    return `${round2(looksFractional ? value * 100 : value)}%`
  }
  return String(value)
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
