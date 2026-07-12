// src/descriptors.test.js
import { describe, it, expect } from 'vitest'
import { structuredCards } from './descriptors.js'

const live = (statType, rows) => ({
  source: 'live', rows, error: null, live_meta: { stat_type: statType },
})

describe('structuredCards — dispatch', () => {
  it('returns null for unknown shapes', () => {
    expect(structuredCards('q', { source: 'sql', rows: [{ a: 1 }] })).toBeNull()
    expect(structuredCards('q', live('nonsense', [{ a: 1 }]))).toBeNull()
  })
  it('returns null when required fields are missing (all cards skip)', () => {
    expect(structuredCards('q', live('stats', [{ unexpected: 1 }]))).toBeNull()
  })
})

describe('live:stats', () => {
  const rows = [
    { board: 'ranked', season_id: 41, rank: 20, rank_points: 2900, max_rank_points: 3000, kills: 90, deaths: 100, wins: 10, losses: 12 },
    { board: 'ranked', season_id: 42, rank: 22, rank_points: 3041, max_rank_points: 3175, kills: 130, deaths: 124, wins: 19, losses: 23 },
    { board: 'casual', season_id: 42, rank: 0, rank_points: 1200, max_rank_points: 1300, kills: 50, deaths: 40, wins: 6, losses: 4 },
  ]
  it('emits one rank card per board using the latest season', () => {
    const cards = structuredCards('what is my rank?', live('stats', rows))
    const ranks = cards.filter((c) => c.kind === 'rank')
    expect(ranks).toHaveLength(2)
    expect(ranks[0]).toMatchObject({
      kind: 'rank', title: 'RANKED', tier: 'Platinum 5', points: '3,041 RP',
      sub: 'MAX: PLATINUM 4 · 3,175 RP',
    })
    expect(ranks[1].tier).toBe('Copper 3')
  })
  it('emits a tiles row per board with K/D and W/L tones', () => {
    const cards = structuredCards('rank?', live('stats', rows))
    const tiles = cards.filter((c) => c.kind === 'tiles')
    expect(tiles[0].title).toBe('RANKED')
    expect(tiles[0].tiles).toEqual([
      { label: 'K/D', value: '1.05', tone: undefined },
      { label: 'KILLS', value: '130', tone: undefined },
      { label: 'DEATHS', value: '124', tone: undefined },
      { label: 'WINS', value: '19', tone: 'good' },
      { label: 'LOSSES', value: '23', tone: 'bad' },
    ])
  })
  it('skips rows with an explicitly null board (treated same as missing)', () => {
    const nullBoardRows = [
      { board: null, rank_points: 1000, kills: 1, deaths: 1, wins: 1, losses: 1 },
    ]
    expect(structuredCards('rank?', live('stats', nullBoardRows))).toBeNull()
  })
})

describe('live:account_info / playtime / ban_status', () => {
  it('account_info with no rows returns null instead of dash tiles', () => {
    expect(structuredCards('level?', live('account_info', []))).toBeNull()
  })
  it('playtime with no rows returns null instead of dash tiles', () => {
    expect(structuredCards('playtime?', live('playtime', []))).toBeNull()
  })
  it('account_info with only level present emits one tile, no dash placeholders', () => {
    const cards = structuredCards('level?', live('account_info', [{ level: 291 }]))
    expect(cards).toEqual([{
      kind: 'tiles', title: undefined,
      tiles: [{ label: 'LEVEL', value: '291', tone: undefined }],
    }])
  })
  it('account_info becomes a tiles row', () => {
    const cards = structuredCards('level?', live('account_info', [
      { level: 291, xp: 88000, platforms: ['uplay'] },
    ]))
    expect(cards).toEqual([{
      kind: 'tiles', title: undefined,
      tiles: [
        { label: 'LEVEL', value: '291', tone: undefined },
        { label: 'XP', value: '88,000', tone: undefined },
        { label: 'PLATFORMS', value: 'uplay', tone: undefined },
      ],
    }])
  })
  it('playtime becomes a tiles row', () => {
    const cards = structuredCards('playtime?', live('playtime', [
      { total_hours_played: 412.5, operator_count: 71 },
    ]))
    expect(cards[0].tiles[0]).toEqual({ label: 'HOURS PLAYED', value: '412.5', tone: undefined })
    expect(cards[0].tiles[1]).toEqual({ label: 'OPERATORS PLAYED', value: '71', tone: undefined })
  })
  it('ban_status becomes a status tile with tone', () => {
    const clean = structuredCards('banned?', live('ban_status', [
      { is_banned: false, ban_count: 0, reasons: [], most_recent_ban_date: null },
    ]))
    expect(clean[0].tiles[0]).toEqual({ label: 'STATUS', value: 'CLEAN', tone: 'good' })
    const banned = structuredCards('banned?', live('ban_status', [
      { is_banned: true, ban_count: 2, reasons: ['Cheating'], most_recent_ban_date: '2025-01-01' },
    ]))
    expect(banned[0].tiles[0]).toEqual({ label: 'STATUS', value: 'BANNED', tone: 'bad' })
    expect(banned[0].tiles[1]).toEqual({ label: 'BANS', value: '2', tone: undefined })
  })
})
