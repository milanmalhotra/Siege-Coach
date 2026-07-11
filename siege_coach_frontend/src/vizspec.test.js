import { describe, it, expect } from 'vitest'
import { answerToVizSpec } from './vizspec.js'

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

  it('maps a single evaluation to radar + gauges', () => {
    const spec = answerToVizSpec('rate my Ace', {
      scores: flatScore, explanation: 'x', error: null, source: 'live' })
    expect(spec.title).toBe('VISUALS — “RATE MY ACE”')
    expect(spec.cards[0]).toMatchObject({
      kind: 'radar', title: 'IMPACT SCORE — ACE', total: 72.5 })
    expect(spec.cards[0].axes[0]).toEqual({ label: 'WIN RATE', value: 61.0 })
    expect(spec.cards[1].kind).toBe('gauges')
    expect(spec.cards[1].tiles).toHaveLength(3)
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
    expect(bars.rows[0]).toEqual({ label: 'Ace', value: 61, display: '61' })
    expect(spec.cards.find((c) => c.kind === 'table').rows).toHaveLength(3)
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
})
