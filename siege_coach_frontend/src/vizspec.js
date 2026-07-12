import { prettyLabel } from './vizFormat.js'
import { fallbackCards } from './fallback.js'
import { structuredCards } from './descriptors.js'

const MAX_TITLE = 60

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

export function answerToVizSpec(question, result) {
  if (result.error || result.source === 'out_of_scope') return null

  let cards = null
  if (result.scores) {
    cards = evaluationCards(result.scores)
  } else {
    cards = structuredCards(question, result)
    if (!cards && Array.isArray(result.rows) && result.rows.length > 0) {
      cards = fallbackCards(result.rows)
    }
  }
  if (!cards || cards.length === 0) return null

  let q = question.toUpperCase()
  if (q.length > MAX_TITLE) q = `${q.slice(0, MAX_TITLE - 1)}…`
  return { title: `VISUALS — “${q}”`, cards }
}
