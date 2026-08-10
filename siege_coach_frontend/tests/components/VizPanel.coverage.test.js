import { describe, it, expect } from 'vitest'
import { RENDERERS } from '../../src/components/VizPanel.jsx'

// The card kinds descriptors.js, fallback.js, and vizspec.js's builders currently produce
// (grep-verified against each file's `kind: '...'` literals). Update this list whenever a
// builder starts emitting a new kind -- this test exists to catch exactly that case landing
// with no matching VizPanel renderer.
const PRODUCED_CARD_KINDS = ['tiles', 'rank', 'table', 'bars', 'line', 'feed', 'radar', 'round-tabs', 'rate-comparison', 'match-replay-launch', 'empty', 'compare']

describe('VizPanel RENDERERS coverage', () => {
  it('has a renderer for every card kind the descriptor/fallback/vizspec builders produce', () => {
    for (const kind of PRODUCED_CARD_KINDS) {
      expect(RENDERERS[kind], `no RENDERERS entry for card kind '${kind}'`).toBeDefined()
    }
  })
})
