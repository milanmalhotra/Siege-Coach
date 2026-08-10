import { prettyLabel } from './vizFormat.js'
import { fallbackCards } from './fallback.js'
import { structuredCards } from './descriptors.js'
import { operatorIconUrl } from './operatorIcons.js'

const MAX_TITLE = 60

function clamp(n) {
  return Math.min(100, Math.max(0, n))
}

function radarCard(flat, title) {
  return {
    kind: 'radar',
    title,
    titleIcon: operatorIconUrl(flat.operator),
    total: flat.total,
    axes: Object.entries(flat.components).map(([key, c]) => ({
      label: prettyLabel(key),
      value: clamp(c.value),
    })),
  }
}

function evaluationCards(scores) {
  if (scores.components) {
    return [radarCard(scores, `IMPACT SCORE — ${scores.operator.toUpperCase()}`)]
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

// Finds the most recent message with a viz-worthy spec. A plain loop that returns on the first
// hit, walking newest-first, rather than mapping answerToVizSpec over every message and
// filtering afterward -- that would recompute a spec for every past message on every render,
// wasted work that grows with conversation length.
export function findLatestVizSpec(messages) {
  for (let i = messages.length - 1; i >= 0; i--) {
    const m = messages[i]
    if (!m.result) continue
    const spec = answerToVizSpec(m.question, m.result)
    if (spec) return spec
  }
  return null
}

export function answerToVizSpec(question, result) {
  if (result.error || result.source === 'out_of_scope') return null

  let cards = null
  if (result.scores) {
    cards = evaluationCards(result.scores)
  } else {
    cards = structuredCards(question, result)
    if (!cards && Array.isArray(result.rows) && result.rows.length > 0) {
      cards = fallbackCards(result.rows, question)
    }
  }
  if (!cards || cards.length === 0) return null

  let q = question.toUpperCase()
  if (q.length > MAX_TITLE) q = `${q.slice(0, MAX_TITLE - 1)}…`
  return { title: `VISUALS — “${q}”`, cards }
}
