import { describe, it, expect } from 'vitest'
import { renderAnswer, buildHistory } from '../../src/utils/chatLogic.js'

describe('renderAnswer', () => {
  it('shows the error when the result has one, ahead of any other branch', () => {
    expect(renderAnswer({ error: 'No data', scores: { total: 10 } })).toBe('No data')
  })

  it('shows the explanation for a scores-shaped result', () => {
    expect(renderAnswer({ error: null, scores: { total: 50 }, explanation: 'Solid work.' }))
      .toBe('Solid work.')
  })

  it('falls back to a placeholder when a scores-shaped result has no explanation', () => {
    expect(renderAnswer({ error: null, scores: { total: 50 }, explanation: null }))
      .toBe('No explanation available.')
  })

  it('prefixes a warning ahead of the explanation for a scores-shaped result', () => {
    expect(renderAnswer({
      error: null, warning: 'Serving a cached result -- the live API budget is exhausted.',
      scores: { total: 50 }, explanation: 'Solid work.',
    })).toBe('Serving a cached result -- the live API budget is exhausted.\n\nSolid work.')
  })

  it('does not prefix anything for a scores-shaped result when warning is absent', () => {
    expect(renderAnswer({ error: null, scores: { total: 50 }, explanation: 'Solid work.' }))
      .toBe('Solid work.')
  })

  it('shows the explanation for a match_detail-shaped result', () => {
    expect(renderAnswer({ error: null, match_detail: { map: 'Chalet' }, explanation: 'Rough round.' }))
      .toBe('Rough round.')
  })

  it('falls back to a placeholder when a match_detail-shaped result has no explanation', () => {
    expect(renderAnswer({ error: null, match_detail: { map: 'Chalet' }, explanation: null }))
      .toBe('No match details available.')
  })

  it('shows narration when present on a plain rows result', () => {
    expect(renderAnswer({ error: null, narration: 'You favor entry frags.', rows: [{ a: 1 }] }))
      .toBe('You favor entry frags.')
  })

  it('points at the visuals panel instead of dumping raw JSON when there is no narration', () => {
    expect(renderAnswer({ error: null, rows: [{ operator: 'Ash' }] }))
      .toBe('See the visuals panel for the full breakdown.')
  })

  it('falls back to a no-data message when rows is empty and there is no narration', () => {
    expect(renderAnswer({ error: null, rows: [] })).toBe('No data returned.')
  })

  it('prefixes a warning ahead of narration when both are present (stale cache serve, issue #114)', () => {
    expect(renderAnswer({
      error: null, warning: 'Rate-limit budget exhausted; showing last cached result.',
      narration: 'Your K/D held steady this season.', rows: [{ a: 1 }],
    })).toBe('Rate-limit budget exhausted; showing last cached result.\n\nYour K/D held steady this season.')
  })

  it('prefixes a warning ahead of the visuals-panel pointer when there is no narration', () => {
    expect(renderAnswer({
      error: null, warning: 'ghost: player not found', rows: [{ operator: 'Ash' }],
    })).toBe('ghost: player not found\n\nSee the visuals panel for the full breakdown.')
  })

  it('does not prefix anything when warning is absent', () => {
    expect(renderAnswer({ error: null, rows: [{ operator: 'Ash' }] }))
      .toBe('See the visuals panel for the full breakdown.')
  })
})

describe('buildHistory', () => {
  it('drops messages that have not answered yet', () => {
    const messages = [
      { id: 1, question: 'Q1', answer: 'A1' },
      { id: 2, question: 'Q2', answer: null },
    ]
    expect(buildHistory(messages)).toEqual([{ question: 'Q1', answer: 'A1' }])
  })

  it('strips down to just question/answer, dropping id/result', () => {
    const messages = [{ id: 1, question: 'Q1', answer: 'A1', result: { rows: [] } }]
    expect(buildHistory(messages)).toEqual([{ question: 'Q1', answer: 'A1' }])
  })

  it('returns an empty array when no messages have answered yet', () => {
    expect(buildHistory([{ id: 1, question: 'Q1', answer: null }])).toEqual([])
  })
})
