import { describe, it, expect } from 'vitest'
import { answerToVizSpec, findLatestVizSpec } from '../../src/utils/vizspec.js'

const flatScore = {
  operator: 'Ace', side: 'Attacker', total: 72.5, low_sample: false,
  components: {
    win_rate: { value: 61.0, weight: 30, tier: 'gold' },
    kd: { value: 70.0, weight: 25, tier: null },
    survival_rate: { value: 55.0, weight: 20, tier: null },
  },
  excluded_components: ['clutch_rate'],
}

describe('answerToVizSpec', () => {
  it('returns null on errors and out_of_scope', () => {
    expect(answerToVizSpec('q', { error: 'nope', rows: [] })).toBeNull()
    expect(answerToVizSpec('q', { source: 'out_of_scope', rows: [], error: 'x' })).toBeNull()
  })

  it('maps a single evaluation to a radar card only', () => {
    const spec = answerToVizSpec('rate my Ace', {
      scores: flatScore, explanation: 'x', error: null, source: 'live' })
    expect(spec.cards).toHaveLength(1)
    expect(spec.cards[0]).toMatchObject({
      kind: 'radar', title: 'IMPACT SCORE — ACE', total: 72.5 })
    // The share used to be appended to the axis name ("WIN RATE · 40%"), where it read as
    // the player's win rate. It travels as its own field now.
    expect(spec.cards[0].axes[0]).toEqual({ label: 'WIN RATE', value: 61.0, weightShare: 40 })
    expect(spec.cards[0].titleIcon).toMatch(/ace\.svg/)
    expect(spec.cards[0].badge).toBeUndefined()
  })

  // Issue #146: the share is of the INCLUDED components' total, not a fixed /100 -- an
  // excluded component like clutch_rate here must not silently understate the others' true
  // contribution. 30+25+20 = 75; win_rate's share is round(30/75*100) = 40%.
  it('shares every axis weight across the included components (issue #146)', () => {
    const spec = answerToVizSpec('rate my Ace', {
      scores: flatScore, explanation: 'x', error: null, source: 'live' })
    expect(spec.cards[0].axes.map((a) => a.weightShare)).toEqual([40, 33, 27])
  })

  it('never puts a percentage in an axis label (issue #303)', () => {
    const spec = answerToVizSpec('rate my Ace', {
      scores: flatScore, explanation: 'x', error: null, source: 'live' })
    expect(spec.cards[0].axes.map((a) => a.label)).toEqual([
      'WIN RATE', 'KD', 'SURVIVAL RATE',
    ])
    for (const axis of spec.cards[0].axes) expect(axis.label).not.toContain('%')
  })

  it('omits weightShare when a component has no weight at all', () => {
    const noWeight = {
      ...flatScore,
      components: { ...flatScore.components, kd: { value: 70.0, weight: null, tier: null } },
    }
    const spec = answerToVizSpec('rate my Ace', {
      scores: noWeight, explanation: 'x', error: null, source: 'live' })
    expect(spec.cards[0].axes.find((a) => a.label === 'KD')).toEqual({ label: 'KD', value: 70.0 })
  })

  // The chart drew two polygons with nothing naming either one.
  it('names the player polygon so the legend can tell it from the reference', () => {
    const spec = answerToVizSpec('rate my Ace', {
      scores: { ...flatScore, roster_average: { win_rate: 50, kd: 62, survival_rate: 48 } },
      explanation: 'x', error: null, source: 'live' })
    expect(spec.cards[0].seriesLabel).toBe('ACE')
    expect(spec.cards[0].reference.label).toBe('ROSTER AVG')
  })

  // The axes carried no scale, so a vertex position meant nothing on its own.
  it('captions the radar with what its axes and its percentages mean', () => {
    const spec = answerToVizSpec('rate my Ace', {
      scores: flatScore, explanation: 'x', error: null, source: 'live' })
    expect(spec.cards[0].verdict).toContain('0-100')
    expect(spec.cards[0].verdict).toContain('weight')
    expect(spec.cards[0].verdict).not.toContain('roster')
    // Without roster ranges the plotted value IS the raw stat for every metric but K/D, so
    // the caption must not claim otherwise.
    expect(spec.cards[0].verdict).not.toContain('not the raw stat')
    // The tooltip is item-triggered on the series; radar axis names are not hoverable.
    expect(spec.cards[0].verdict).not.toContain('Hover an axis')
  })

  it('says the axes are roster-scaled only when the backend actually sent ranges', () => {
    const spec = answerToVizSpec('rate my Ace', {
      scores: {
        ...flatScore,
        roster_ranges: {
          win_rate: { min: 41, max: 81 },
          kd: { min: 20, max: 100 },
          survival_rate: { min: 30, max: 70 },
        },
      },
      explanation: 'x', error: null, source: 'live' })
    expect(spec.cards[0].verdict).toContain('roster')
  })

  it('drops the weight sentence from the caption when no component has a weight', () => {
    const noWeights = {
      ...flatScore,
      components: {
        win_rate: { value: 61.0, weight: null, tier: null },
        kd: { value: 70.0, weight: null, tier: null },
      },
    }
    const spec = answerToVizSpec('rate my Ace', {
      scores: noWeights, explanation: 'x', error: null, source: 'live' })
    expect(spec.cards[0].verdict).not.toContain('weight')
  })

  // Issue #213: the radar floated in unanchored space -- a reference polygon anchors it.
  it('adds a roster-average reference polygon when roster_average is present', () => {
    const spec = answerToVizSpec('rate my Ace', {
      scores: { ...flatScore, roster_average: { win_rate: 50, kd: 62, survival_rate: 48 } },
      explanation: 'x', error: null, source: 'live' })
    expect(spec.cards[0].reference).toEqual({
      label: 'ROSTER AVG',
      // Same order as axes: win_rate, kd, survival_rate.
      values: [50, 62, 48],
    })
  })

  // Issue #287: K/D's value is normalized 0-100 while the others are raw percentages, so the
  // polygon's shape read as something it wasn't. Each axis is scaled against the player's own
  // roster, which needs no quality thresholds the knowledge base does not define.
  it('scales each axis against the roster range when the backend sends one', () => {
    const spec = answerToVizSpec('rate my Ace', {
      scores: {
        ...flatScore,
        roster_ranges: {
          win_rate: { min: 41, max: 81 },
          kd: { min: 20, max: 100 },
          survival_rate: { min: 30, max: 30 },
        },
      },
      explanation: 'x', error: null, source: 'live' })
    const byLabel = Object.fromEntries(
      spec.cards[0].axes.map((a) => [a.label, a.value]))
    // flatScore: win_rate 61 -> (61-41)/40 = 50; kd 70 -> (70-20)/80 = 62.5.
    expect(byLabel['WIN RATE']).toBe(50)
    expect(byLabel['KD']).toBe(62.5)
    // A zero-width range cannot be scaled; the raw value passes through.
    expect(byLabel['SURVIVAL RATE']).toBe(flatScore.components.survival_rate.value)
  })

  it('scales the reference polygon on the same axes as the operator', () => {
    const spec = answerToVizSpec('rate my Ace', {
      scores: {
        ...flatScore,
        roster_average: { win_rate: 50, kd: 60, survival_rate: 48 },
        roster_ranges: {
          win_rate: { min: 40, max: 60 },
          kd: { min: 20, max: 100 },
          survival_rate: { min: 40, max: 60 },
        },
      },
      explanation: 'x', error: null, source: 'live' })
    expect(spec.cards[0].reference.values).toEqual([50, 50, 40])
  })

  it('falls back to raw values when the backend sends no ranges', () => {
    const spec = answerToVizSpec('rate my Ace', {
      scores: { ...flatScore, roster_average: { win_rate: 50, kd: 62, survival_rate: 48 } },
      explanation: 'x', error: null, source: 'live' })
    expect(spec.cards[0].reference.values).toEqual([50, 62, 48])
  })

  it('omits the reference polygon when roster_average is absent', () => {
    const spec = answerToVizSpec('rate my Ace', {
      scores: flatScore, explanation: 'x', error: null, source: 'live' })
    expect(spec.cards[0].reference).toBeUndefined()
  })

  it('omits the reference polygon rather than fabricate a missing axis value', () => {
    // roster_average lacks survival_rate entirely -- never render a partial/fake polygon.
    const spec = answerToVizSpec('rate my Ace', {
      scores: { ...flatScore, roster_average: { win_rate: 50, kd: 62 } },
      explanation: 'x', error: null, source: 'live' })
    expect(spec.cards[0].reference).toBeUndefined()
  })

  // Issue #141: low_sample already flows through the score payload but was never rendered
  // -- a radar off a handful of rounds looked identical to one off hundreds.
  // Issue #211: score_roster() computed a full ranking then answer_evaluation() discarded
  // everything but the pick -- the player couldn't see runners-up or margins.
  it('adds a ranked bars card beside the radar when roster is present', () => {
    const spec = answerToVizSpec("who's my best attacker?", {
      scores: { ...flatScore, roster: [{ operator: 'Ace', total: 72.5 }, { operator: 'Sledge', total: 50.25 }] },
      explanation: 'x', error: null, source: 'live' })
    expect(spec.cards.map((c) => c.kind)).toEqual(['radar', 'bars'])
    expect(spec.cards[1]).toMatchObject({
      title: 'ROSTER RANKING — ACE',
      rows: [
        { label: 'Ace', value: 72.5, display: '72.5' },
        { label: 'Sledge', value: 50.25, display: '50.25' },
      ],
    })
    expect(spec.cards[1].rows[0].icon).toMatch(/ace\.svg/)
  })

  it('omits the roster ranking card when roster is absent (named-operator question)', () => {
    const spec = answerToVizSpec('rate my Ace', {
      scores: flatScore, explanation: 'x', error: null, source: 'live' })
    expect(spec.cards.map((c) => c.kind)).toEqual(['radar'])
  })

  it('adds a roster ranking card per side for a dual-side evaluation', () => {
    const spec = answerToVizSpec('best ops?', {
      scores: {
        attacker: { ...flatScore, operator: 'Ace', roster: [{ operator: 'Ace', total: 72.5 }] },
        defender: { ...flatScore, operator: 'Thorn', roster: [{ operator: 'Thorn', total: 61.26 }] },
      },
      explanation: 'x', error: null, source: 'live' })
    expect(spec.cards.map((c) => c.kind)).toEqual(['radar', 'bars', 'radar', 'bars'])
  })

  it('adds a LOW SAMPLE badge to the radar when low_sample is true', () => {
    const spec = answerToVizSpec('rate my Maverick', {
      scores: { ...flatScore, low_sample: true }, explanation: 'x', error: null, source: 'live' })
    expect(spec.cards[0].badge).toEqual({ text: 'LOW SAMPLE', tone: 'warn' })
  })

  it('badges only the low-sample side of a dual evaluation', () => {
    const spec = answerToVizSpec('best ops?', {
      scores: {
        attacker: { ...flatScore, operator: 'Ace', low_sample: true },
        defender: { ...flatScore, operator: 'Rook', low_sample: false },
      },
      explanation: 'x', error: null, source: 'live' })
    const radars = spec.cards.filter((c) => c.kind === 'radar')
    expect(radars[0].badge).toEqual({ text: 'LOW SAMPLE', tone: 'warn' })
    expect(radars[1].badge).toBeUndefined()
  })

  // Issue #212: a diagnosis follow-up ("what's dragging my score down") re-rendered the
  // identical radar, which neither orders nor quantifies the drag.
  it('prepends a sorted score-drag bars card for diagnosis phrasings', () => {
    const spec = answerToVizSpec("what's dragging my Ace score down?", {
      scores: flatScore, explanation: 'x', error: null, source: 'live' })
    expect(spec.cards).toHaveLength(2)
    expect(spec.cards[0].kind).toBe('bars')
    expect(spec.cards[0].title).toBe('SCORE DRAG — ACE')
    // weight * (100 - value) / 100, biggest drag first
    expect(spec.cards[0].rows).toEqual([
      { label: 'WIN RATE', value: 11.7, display: '-11.7 PTS' },
      { label: 'SURVIVAL RATE', value: 9, display: '-9 PTS' },
      { label: 'KD', value: 7.5, display: '-7.5 PTS' },
    ])
    expect(spec.cards[1].kind).toBe('radar')
  })

  it('adds a drag card per side for a dual-evaluation diagnosis', () => {
    const spec = answerToVizSpec('what should I improve?', {
      scores: { attacker: flatScore, defender: null },
      explanation: 'x', error: null, source: 'live' })
    expect(spec.cards.map((c) => c.kind)).toEqual(['bars', 'radar'])
    expect(spec.cards[0].title).toBe('SCORE DRAG — ATTACK: ACE')
  })

  it('maps a dual evaluation to two radars and no gauges', () => {
    const spec = answerToVizSpec('best ops?', {
      scores: { attacker: flatScore, defender: null },
      explanation: 'x', error: null, source: 'live' })
    expect(spec.cards).toHaveLength(1)
    expect(spec.cards[0].title).toBe('IMPACT SCORE — ATTACK: ACE')
  })

  it('maps label+numeric rows to table plus sorted bars', () => {
    const rows = [
      { operator: 'Mute', win_rate: 41 },
      { operator: 'Ace', win_rate: 61 },
      { operator: 'Thorn', win_rate: 58 },
    ]
    const spec = answerToVizSpec('win rates?', { rows, error: null, source: 'sql' })
    const bars = spec.cards.find((c) => c.kind === 'bars')
    expect(bars.title).toBe('WIN RATE')
    // toMatchObject, not toEqual -- these are real operator names, so issue #207's icon
    // detection legitimately adds an `icon` field; this test's concern is bar sorting.
    expect(bars.rows[0]).toMatchObject({ label: 'Ace', value: 61, display: '61' })
    expect(spec.cards.find((c) => c.kind === 'table').rows).toHaveLength(3)
  })

  it('passes the question through so fallback bars chart the asked metric (issue #209)', () => {
    const rows = [
      { operator: 'Ash', wins: 120, win_pct: 48 },
      { operator: 'Ace', wins: 80, win_pct: 61 },
    ]
    const spec = answerToVizSpec('which operator had the most wins', {
      rows, error: null, source: 'sql' })
    const bars = spec.cards.find((c) => c.kind === 'bars')
    expect(bars.title).toBe('WINS')
    expect(bars.rows[0].label).toBe('Ash')
  })

  it('gives table only when no numeric column varies', () => {
    const rows = [{ name: 'Ash', side: 'Attacker' }, { name: 'Mute', side: 'Defender' }]
    const spec = answerToVizSpec('sides?', { rows, error: null, source: 'sql' })
    expect(spec.cards.map((c) => c.kind)).toEqual(['table'])
  })

  it('truncates long questions to 60 chars in the title', () => {
    const q = 'x'.repeat(80)
    const spec = answerToVizSpec(q, { rows: [{ a: 1 }, { a: 2 }], error: null, source: 'sql' })
    expect(spec.title.length).toBeLessThanOrEqual('VISUALS — “”'.length + 61)
    expect(spec.title.endsWith('…”')).toBe(true)
  })

  it('returns null for empty rows with no scores', () => {
    expect(answerToVizSpec('q', { rows: [], error: null, source: 'sql' })).toBeNull()
  })

  it('still renders cards when a warning is present alongside data (stale-cache serve, issue #114)', () => {
    // 3 rows, not 2 -- this test's own concern is "warning doesn't suppress the chart," not
    // which chart kind a 2-row rate result now picks (issue #225).
    const rows = [
      { operator: 'Mute', win_rate: 41 }, { operator: 'Ace', win_rate: 61 }, { operator: 'Thorn', win_rate: 58 },
    ]
    const spec = answerToVizSpec('win rates?', {
      rows, error: null, warning: 'Rate-limit budget exhausted; showing last cached result.',
      source: 'sql',
    })
    expect(spec).not.toBeNull()
    expect(spec.cards.some((c) => c.kind === 'bars')).toBe(true)
  })
})

describe('findLatestVizSpec', () => {
  const vizWorthyRows = [
    { operator: 'Mute', win_rate: 41 }, { operator: 'Ace', win_rate: 61 }, { operator: 'Thorn', win_rate: 58 },
  ]
  const vizWorthy = { question: 'win rates?', result: { rows: vizWorthyRows, error: null, source: 'sql' } }
  const notVizWorthy = { question: 'anything', result: { rows: [], error: null, source: 'sql' } }
  const noResultYet = { question: 'pending', result: null }

  // Issue #208: a text-only newest answer must NOT resurrect an older question's cards --
  // the player reads stale charts as describing the current answer.
  it('returns an empty-state spec when the newest answered turn has no visuals', () => {
    const spec = findLatestVizSpec([vizWorthy, notVizWorthy, noResultYet])
    expect(spec.cards).toHaveLength(1)
    expect(spec.cards[0].kind).toBe('empty')
    expect(spec.title).toContain('ANYTHING')
  })

  it('finds a viz-worthy message when it is the newest answered one', () => {
    const spec = findLatestVizSpec([notVizWorthy, vizWorthy])
    expect(spec).not.toBeNull()
    expect(spec.cards.some((c) => c.kind === 'bars')).toBe(true)
  })

  it('keeps the previous visuals while the newest turn is still pending', () => {
    const spec = findLatestVizSpec([vizWorthy, noResultYet])
    expect(spec).not.toBeNull()
    expect(spec.cards.some((c) => c.kind === 'bars')).toBe(true)
  })

  it('shows the empty state even for an out-of-scope refusal', () => {
    const refusal = {
      question: 'what is the weather',
      result: { source: 'out_of_scope', rows: [], error: 'x' },
    }
    const spec = findLatestVizSpec([vizWorthy, refusal])
    expect(spec.cards[0].kind).toBe('empty')
  })

  it('returns null for an empty message list', () => {
    expect(findLatestVizSpec([])).toBeNull()
  })

  it('returns null when no message has answered yet', () => {
    expect(findLatestVizSpec([noResultYet])).toBeNull()
  })

  // The cards a player actually reads live in this panel, so the spec has to carry the
  // population they were built from, not just the chat bubble beside it.
  it('carries the data-source badge for the answer it built cards from', () => {
    expect(findLatestVizSpec([vizWorthy]).source.label).toBe('Season 5 ranked, 2017')
    const live = { question: 'my kd?', result: { rows: [{ player: 'GreasyJam', kd: 1.1 }], error: null, source: 'live' } }
    expect(findLatestVizSpec([live]).source.label).toBe('Live account stats')
  })

  it('carries the badge on the empty-state spec too, so a text-only answer is still attributed', () => {
    const spec = findLatestVizSpec([vizWorthy, notVizWorthy])
    expect(spec.cards[0].kind).toBe('empty')
    expect(spec.source.label).toBe('Season 5 ranked, 2017')
  })

  it('leaves source null when there is no population to name', () => {
    const refusal = {
      question: 'what is the weather',
      result: { source: 'out_of_scope', rows: [], error: 'x' },
    }
    expect(findLatestVizSpec([refusal]).source).toBeNull()
  })

  it('stops at the first hit without evaluating older messages', () => {
    const poison = {
      question: 'q',
      result: { get rows() { throw new Error('should not be evaluated') }, error: null, source: 'sql' },
    }
    // poison is older (index 0); vizWorthy is newest (index 1) -- the loop must return at
    // vizWorthy without ever reading poison.result.rows.
    const spec = findLatestVizSpec([poison, vizWorthy])
    expect(spec).not.toBeNull()
  })
})
