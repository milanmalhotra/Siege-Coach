const MAX_TITLE = 60
const MAX_TABLE_COLS = 6
const MAX_TABLE_ROWS = 8

function prettyLabel(key) {
  return key.replaceAll('_', ' ').toUpperCase()
}

function clamp(n) {
  return Math.min(100, Math.max(0, n))
}

function radarCard(flat, title) {
  return {
    kind: 'radar',
    title,
    total: flat.total,
    axes: Object.entries(flat.components).map(([key, c]) => ({
      label: prettyLabel(key),
      value: clamp(c.value),
    })),
  }
}

function evaluationCards(scores) {
  if (scores.components) {
    const radar = radarCard(scores, `IMPACT SCORE — ${scores.operator.toUpperCase()}`)
    return [radar, { kind: 'gauges', tiles: radar.axes.map((a) => ({ ...a })) }]
  }
  const cards = []
  if (scores.attacker) {
    cards.push(radarCard(scores.attacker,
      `IMPACT SCORE — ATTACK: ${scores.attacker.operator.toUpperCase()}`))
  }
  if (scores.defender) {
    cards.push(radarCard(scores.defender,
      `IMPACT SCORE — DEFENSE: ${scores.defender.operator.toUpperCase()}`))
  }
  return cards
}

function findColumn(rows, predicate) {
  return Object.keys(rows[0]).find((key) => rows.every((r) => predicate(r[key])))
}

function rowCards(rows) {
  const columns = Object.keys(rows[0]).slice(0, MAX_TABLE_COLS)
  const cards = []

  if (rows.length >= 2 && rows.length <= 12) {
    const labelKey = findColumn(rows, (v) => typeof v === 'string')
    const valueKey = Object.keys(rows[0]).find(
      (key) =>
        rows.every((r) => typeof r[key] === 'number') &&
        new Set(rows.map((r) => r[key])).size > 1,
    )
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

  cards.push({
    kind: 'table',
    title: 'RESULT DATA',
    columns,
    rows: rows.slice(0, MAX_TABLE_ROWS).map((r) =>
      columns.map((c) => (r[c] === null || r[c] === undefined ? '—' : String(r[c]))),
    ),
  })
  return cards
}

export function answerToVizSpec(question, result) {
  if (result.error || result.source === 'out_of_scope') return null

  let cards = []
  if (result.scores) {
    cards = evaluationCards(result.scores)
  } else if (Array.isArray(result.rows) && result.rows.length > 0) {
    cards = rowCards(result.rows)
  }
  if (cards.length === 0) return null

  let q = question.toUpperCase()
  if (q.length > MAX_TITLE) q = `${q.slice(0, MAX_TITLE - 1)}…`
  return { title: `VISUALS — “${q}”`, cards }
}
