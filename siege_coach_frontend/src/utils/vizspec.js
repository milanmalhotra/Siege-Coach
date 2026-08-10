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
    // low_sample already flowed through the score payload but was never rendered -- a
    // radar off a handful of rounds looked identical to one off hundreds (issue #141).
    ...(flat.low_sample ? { badge: { text: 'LOW SAMPLE', tone: 'warn' } } : {}),
  }
}

// "What's dragging it down" phrasings want a diagnosis, not another profile radar
// (issue #212).
const DIAGNOSIS = /drag|improv|weak|worst|fix|work on|hurt|holding|costing|bring.*down/i

// Points each component costs the total vs a perfect 100: weight * (100 - value) / 100.
// Sorted descending so the biggest drag is literally the longest bar. Pure display math
// over the deterministic score payload -- nothing here is computed by the LLM.
function dragCard(flat, title) {
  const rows = Object.entries(flat.components)
    .filter(([, c]) => c.weight != null)
    .map(([key, c]) => {
      const lost = Math.round(c.weight * (100 - clamp(c.value))) / 100
      return { label: prettyLabel(key), value: lost, display: `-${lost} PTS` }
    })
    .sort((a, b) => b.value - a.value)
  return rows.length ? { kind: 'bars', title, rows } : null
}

function evaluationCards(scores, question) {
  const diagnose = DIAGNOSIS.test(question)
  const cards = []
  const sides = scores.components
    ? [[scores, `— ${scores.operator.toUpperCase()}`]]
    : [
      ...(scores.attacker ? [[scores.attacker, `— ATTACK: ${scores.attacker.operator.toUpperCase()}`]] : []),
      ...(scores.defender ? [[scores.defender, `— DEFENSE: ${scores.defender.operator.toUpperCase()}`]] : []),
    ]
  for (const [flat, suffix] of sides) {
    if (diagnose) {
      const drag = dragCard(flat, `SCORE DRAG ${suffix}`)
      if (drag) cards.push(drag)
    }
    cards.push(radarCard(flat, `IMPACT SCORE ${suffix}`))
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
    cards = evaluationCards(result.scores, question)
  } else {
    cards = structuredCards(question, result)
    if (!cards && Array.isArray(result.rows) && result.rows.length > 0) {
      cards = fallbackCards(result.rows, question)
    }
  }
  if (!cards || cards.length === 0) return null

  return { title: specTitle(question), cards }
}
