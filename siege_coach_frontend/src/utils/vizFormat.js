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
