import { describe, it, expect } from 'vitest'
import { describeSource } from '../../src/utils/dataSource.js'

describe('describeSource', () => {
  it('names the 2017 season on historical answers', () => {
    const badge = describeSource({ source: 'sql', rows: [{ name: 'Rook' }], error: null })
    expect(badge.label).toBe('Season 5 ranked, 2017')
    expect(badge.detail).toMatch(/many players/i)
    expect(badge.detail).toMatch(/not current/i)
  })

  it('names the whole account on live answers', () => {
    const badge = describeSource({ source: 'live', rows: [{ player: 'GreasyJam' }], error: null })
    expect(badge.label).toBe('Live account stats')
    expect(badge.detail).toMatch(/whole account/i)
  })

  it('names the local replays on every replay-backed source', () => {
    for (const source of ['replay_match_history', 'replay_match_detail', 'replay_coaching_signal']) {
      const badge = describeSource({ source, rows: [], error: null })
      expect(badge.label, source).toBe('Your local replays')
      expect(badge.detail, source).toMatch(/ingested/i)
    }
  })

  it('describes the Impact Score evaluation, which is live-backed but has no rows', () => {
    const badge = describeSource({ source: 'live', scores: { operator: 'Ash', total: 71 }, error: null })
    expect(badge.label).toBe('Live account stats')
  })

  // The badge is provenance for data. A refusal, a proxy rejection or a failed answer has no
  // population behind it, so it gets no badge rather than an empty or misleading one.
  it('returns null when there is no data to attribute', () => {
    expect(describeSource({ source: 'out_of_scope', error: 'Outside what I can help with' })).toBeNull()
    expect(describeSource({ source: 'proxy', error: 'Invite code rejected' })).toBeNull()
    expect(describeSource({ source: 'sql', error: 'relation does not exist' })).toBeNull()
    expect(describeSource(null)).toBeNull()
    expect(describeSource(undefined)).toBeNull()
  })

  it('degrades to an explicit unknown rather than an empty badge', () => {
    const badge = describeSource({ source: 'some_future_agent', rows: [{ a: 1 }], error: null })
    expect(badge.label).toBe('Source unknown')
    expect(badge.detail).toBeTruthy()
  })

  it('treats a missing source as no badge at all, not as unknown', () => {
    // /api/ask's own exception handler returns a bare {"error": ...}; renderAnswer already
    // shows that text and there is nothing to attribute.
    expect(describeSource({ error: 'Request failed' })).toBeNull()
    expect(describeSource({ rows: [] })).toBeNull()
  })

  it('never returns an empty label or detail for a badge it does return', () => {
    const sources = ['sql', 'live', 'replay_match_history', 'replay_match_detail',
                     'replay_coaching_signal', 'unrecognized']
    for (const source of sources) {
      const badge = describeSource({ source, rows: [], error: null })
      expect(badge.label.length, source).toBeGreaterThan(0)
      expect(badge.detail.length, source).toBeGreaterThan(0)
    }
  })
})
