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

function specTitle(question) {
  let q = question.toUpperCase()
  if (q.length > MAX_TITLE) q = `${q.slice(0, MAX_TITLE - 1)}…`
  return `VISUALS — “${q}”`
}

// The spec for the newest ANSWERED message. Messages still awaiting a result are skipped so
// the panel doesn't flash empty mid-answer, but the walk stops at the first answered turn:
// a text-only answer gets an explicit empty-state card rather than resurrecting an older
// question's cards, which read as describing the current answer (issue #208).
export function findLatestVizSpec(messages) {
  for (let i = messages.length - 1; i >= 0; i--) {
    const m = messages[i]
    if (!m.result) continue
    const spec = answerToVizSpec(m.question, m.result)
    if (spec) return spec
    return {
      title: specTitle(m.question),
      cards: [{ kind: 'empty', text: 'No visuals for this answer.' }],
    }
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

  return { title: specTitle(question), cards }
}
