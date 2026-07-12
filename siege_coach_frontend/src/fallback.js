import { prettyLabel } from './vizFormat.js'

const MAX_TABLE_COLS = 6
const MAX_TABLE_ROWS = 8
const DENY = /(^|_)id$|^rank$|^season$|_number$/
const PREFER = /_pct$|_rate$|_ratio$|^kd$|^kd_|_kd$|^avg_|^total_/

export function classifyColumn(key) {
  if (DENY.test(key)) return 'denied'
  if (PREFER.test(key)) return 'preferred'
  return 'neutral'
}

function isNumericColumn(rows, key) {
  return rows.every((r) => typeof r[key] === 'number')
}

function pickBarMetric(rows) {
  const keys = Object.keys(rows[0])
  const varies = (key) => new Set(rows.map((r) => r[key])).size > 1
  const candidates = keys.filter(
    (k) => classifyColumn(k) !== 'denied' && isNumericColumn(rows, k) && varies(k),
  )
  return candidates.find((k) => classifyColumn(k) === 'preferred') ?? candidates[0] ?? null
}

function pickLabelColumn(rows) {
  return Object.keys(rows[0]).find((key) => {
    if (!rows.every((r) => typeof r[key] === 'string')) return false
    return new Set(rows.map((r) => r[key])).size === rows.length
  }) ?? null
}

function orderedColumns(rows) {
  const keys = Object.keys(rows[0])
  // Priority: string (label-ish) columns, then preferred metrics, then neutral,
  // denied last. Stable within each class (original order preserved).
  const rank = (k) => {
    if (classifyColumn(k) === 'denied') return 3
    if (rows.every((r) => typeof r[k] === 'string')) return 0
    const c = classifyColumn(k)
    return c === 'preferred' ? 1 : 2
  }
  return keys
    .map((k, i) => ({ k, i, r: rank(k) }))
    .sort((a, b) => a.r - b.r || a.i - b.i)
    .map(({ k }) => k)
    .slice(0, MAX_TABLE_COLS)
}

export function fallbackCards(rows) {
  const cards = []

  if (rows.length >= 2 && rows.length <= 12) {
    const labelKey = pickLabelColumn(rows)
    const valueKey = pickBarMetric(rows)
    if (labelKey && valueKey) {
      cards.push({
        kind: 'bars',
        title: prettyLabel(valueKey),
        rows: rows
          .map((r) => ({ label: r[labelKey], value: r[valueKey], display: String(r[valueKey]) }))
          .sort((a, b) => b.value - a.value),
      })
    }
  }

  const columns = orderedColumns(rows)
  cards.push({
    kind: 'table',
    title: 'RESULT DATA',
    columns: columns.map(prettyLabel),
    rows: rows.slice(0, MAX_TABLE_ROWS).map((r) =>
      columns.map((c) => (r[c] === null || r[c] === undefined ? '—' : String(r[c]))),
    ),
  })
  return cards
}
