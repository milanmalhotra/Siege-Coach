import { prettyLabel, fmtCell } from './vizFormat.js'
import { operatorIconUrl } from './operatorIcons.js'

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

// pct/percent/ratio and their plural forms all collapse to 'rate' so "win rate" in a
// question can find a win_pct column, and vice versa.
const SYNONYM = { pct: 'rate', percent: 'rate', percentage: 'rate', ratio: 'rate' }

function stem(word) {
  const w = SYNONYM[word] ?? word
  return w.replace(/es$|s$/, '')
}

function columnTokens(key) {
  return key.toLowerCase().split('_').filter(Boolean).map(stem)
}

function questionTokens(question) {
  return new Set(
    question.toLowerCase().replace(/\bk\/d\b/g, 'kd')
      .split(/[^a-z0-9]+/).filter(Boolean).map(stem),
  )
}

// The column whose name tokens best overlap the question's words, or null when nothing
// overlaps. Fraction-of-tokens-matched beats absolute hits so "most wins" picks `wins`
// (1/1) over `win_rate` (1/2); absolute hits break the tie the other way for "best win
// rate" (`win_rate` 2/2 over `wins` 1/1).
function questionMatchedMetric(candidates, question) {
  const asked = questionTokens(question)
  if (!asked.size) return null
  let best = null
  for (const key of candidates) {
    const parts = columnTokens(key)
    const hits = parts.filter((p) => asked.has(p)).length
    if (!hits) continue
    const frac = hits / parts.length
    if (!best || frac > best.frac || (frac === best.frac && hits > best.hits)) {
      best = { key, frac, hits }
    }
  }
  return best?.key ?? null
}

function pickBarMetric(rows, question) {
  const keys = Object.keys(rows[0])
  const varies = (key) => new Set(rows.map((r) => r[key])).size > 1
  const candidates = keys.filter(
    (k) => classifyColumn(k) !== 'denied' && isNumericColumn(rows, k) && varies(k),
  )
  const asked = questionMatchedMetric(candidates, question)
  if (asked) return { key: asked, fromQuestion: true }
  const guessed = candidates.find((k) => classifyColumn(k) === 'preferred') ?? candidates[0] ?? null
  return { key: guessed, fromQuestion: false }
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

const MAX_SCALAR_NUMERIC = 3

// A single-row answer IS the number(s): render big stat tiles, not a one-cell
// "RESULT DATA" table heavier than the answer itself (issue #139). Wide rows
// (more than 3 numeric fields) stay tabular.
function scalarTiles(row) {
  const keys = Object.keys(row).filter(
    (k) => classifyColumn(k) !== 'denied' && row[k] !== null && row[k] !== undefined,
  )
  const numeric = keys.filter((k) => typeof row[k] === 'number')
  if (!keys.length || numeric.length > MAX_SCALAR_NUMERIC) return null
  return {
    kind: 'tiles',
    tiles: keys.map((k) => ({ label: prettyLabel(k), value: String(row[k]) })),
  }
}

export function fallbackCards(rows, question = '') {
  if (rows.length === 1) {
    const tiles = scalarTiles(rows[0])
    if (tiles) return [tiles]
  }

  const cards = []
  const metric = pickBarMetric(rows, question)

  if (rows.length >= 2 && rows.length <= 12) {
    const labelKey = pickLabelColumn(rows)
    if (labelKey && metric.key) {
      // The historical SQL path has no schema-typed "operator" column the way the live
      // API path does, so icons are only attached when EVERY label resolves to a real
      // vendored operator -- a single miss means the labels are something else entirely
      // (a map, a weapon, a username), and a half-iconed chart would be worse than none
      // (issue #207).
      const icons = rows.map((r) => operatorIconUrl(r[labelKey]))
      const allResolve = icons.every((i) => i != null)
      cards.push({
        kind: 'bars',
        title: prettyLabel(metric.key),
        rows: rows
          .map((r, i) => ({
            label: r[labelKey], value: r[metric.key], display: String(r[metric.key]),
            ...(allResolve ? { icon: icons[i] } : {}),
          }))
          .sort((a, b) => b.value - a.value),
      })
    }
  }

  // Only a question-matched metric re-orders the table: SQL's own ORDER BY may be the
  // answer's ordering, and re-sorting by a regex-guessed column could contradict it.
  const tableRows = metric.fromQuestion
    ? [...rows].sort((a, b) => b[metric.key] - a[metric.key])
    : rows
  const columns = orderedColumns(rows)
  // Whole-column values, not per-row -- fmtCell (issue #145) needs every value in a _rate
  // column to decide whether it's an anomalous 0-1 fraction that needs rescaling.
  const columnValues = Object.fromEntries(columns.map((c) => [c, rows.map((r) => r[c])]))
  const table = {
    kind: 'table',
    title: 'RESULT DATA',
    columns: columns.map(prettyLabel),
    rows: tableRows.slice(0, MAX_TABLE_ROWS).map((r) =>
      columns.map((c) => fmtCell(c, r[c], columnValues[c])),
    ),
  }
  if (metric.fromQuestion) table.highlightRow = 0
  cards.push(table)
  return cards
}
