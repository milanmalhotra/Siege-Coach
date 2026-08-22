import { prettyLabel } from './vizFormat.js'
import { describeSource } from './dataSource.js'
import { fallbackCards } from './fallback.js'
import { structuredCards } from './descriptors.js'
import { operatorIconUrl } from './operatorIcons.js'

const MAX_TITLE = 60

function clamp(n) {
  return Math.min(100, Math.max(0, n))
}

function round2(n) {
  return Math.round(n * 100) / 100
}

// Weights (e.g. win_rate: 38) sum to 100 across the full component set, but an excluded
// component (entry_success_rate for a Defender, clutch_rate with no clutch situations)
// shrinks that sum -- share is computed against the INCLUDED components' own total, not a
// fixed /100, so it reflects each axis's real contribution to the total actually shown,
// not an understated one (issue #146).
function weightShares(components) {
  const totalWeight = Object.values(components).reduce((s, c) => s + (c.weight ?? 0), 0)
  const shares = {}
  for (const [key, c] of Object.entries(components)) {
    shares[key] = totalWeight > 0 && c.weight != null
      ? Math.round((c.weight / totalWeight) * 100) : null
  }
  return shares
}

// Rendered under the chart by VizPanel. The axes carry no printed unit, so a vertex halfway
// out means nothing without this, and nothing else says the tooltip percentages are weights.
function radarCaption(rosterScaled, hasWeights) {
  const scale = rosterScaled
    ? 'Axes run 0-100, each scaled across your roster rather than showing the raw stat.'
    : 'Axes run 0-100. Every metric except K/D is already a percentage; K/D is scaled onto that range.'
  return hasWeights
    ? `${scale} Hover a point on the polygon for its weight in the score; that percentage is a weight, not your value.`
    : scale
}

function radarCard(flat, title) {
  const keys = Object.keys(flat.components)
  const shares = weightShares(flat.components)
  // The raw component values are not comparable across axes: K/D's is normalized 0-100 while
  // the rest are raw percentages, so an identical 100 means "K/D at or above 1.3" on one axis
  // and "100%" on another, and the polygon's shape reads as something it isn't (issue #287).
  // Scaling each axis against the player's own roster fixes the shape without inventing
  // quality thresholds the evaluation knowledge base does not define. Absent ranges (a roster
  // under two, or an older response) fall back to the raw values. Rounded because the
  // tooltip prints the scaled value verbatim, and unrounded it lands on 55.00000000000001.
  const scale = (key, value) => {
    const range = flat.roster_ranges && flat.roster_ranges[key]
    if (!range || range.max === range.min) return clamp(value)
    return round2(clamp(((value - range.min) / (range.max - range.min)) * 100))
  }
  const card = {
    kind: 'radar',
    title,
    titleIcon: operatorIconUrl(flat.operator),
    total: flat.total,
    // The weight share stays off the label. Sitting beside the metric name it reads as the
    // player's own value for that metric and contradicts the prose, so it is carried as a
    // field and shown only in the tooltip, where the word "weight" travels with it.
    axes: keys.map((key) => ({
      label: prettyLabel(key),
      value: scale(key, flat.components[key].value),
      ...(shares[key] != null ? { weightShare: shares[key] } : {}),
    })),
    // Names the player's polygon for the legend; the reference polygon names itself below.
    seriesLabel: String(flat.operator).toUpperCase(),
    verdict: radarCaption(Boolean(flat.roster_ranges), keys.some((key) => shares[key] != null)),
    // low_sample already flowed through the score payload but was never rendered -- a
    // radar off a handful of rounds looked identical to one off hundreds (issue #141).
    ...(flat.low_sample ? { badge: { text: 'LOW SAMPLE', tone: 'warn' } } : {}),
  }
  // The radar floated in unanchored 0-100 space with no "is this good?" reference
  // (issue #213). roster_average is keyed by component name, not pre-ordered to match
  // axes -- and may be missing a key some other roster operator lacked. All-or-nothing:
  // a partial polygon would fabricate a value for an axis with no real roster data.
  if (flat.roster_average) {
    const values = keys.map((key) => flat.roster_average[key])
    if (values.every((v) => v != null)) {
      card.reference = {
        label: 'ROSTER AVG',
        values: keys.map((key, i) => scale(key, values[i])),
      }
    }
  }
  return card
}

// score_roster() computes a full ranking; answer_evaluation() used to discard everything
// but the single pick (issue #211). Already sorted descending by the backend -- the winner
// is self-evidently the top bar, no extra highlight needed.
function rosterCard(flat, title) {
  return {
    kind: 'bars',
    title,
    rows: flat.roster.map((r) => ({
      label: r.operator, value: r.total, display: String(r.total), icon: operatorIconUrl(r.operator),
    })),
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
    if (flat.roster) cards.push(rosterCard(flat, `ROSTER RANKING ${suffix}`))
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
      source: describeSource(m.result),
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

  return { title: specTitle(question), source: describeSource(result), cards }
}
