// src/descriptors.test.js
import { describe, it, expect } from 'vitest'
import { structuredCards, matchMetrics } from '../../src/utils/descriptors.js'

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
      // Uppercase display is applied by CSS (.rajdhani / .rank-sub's text-transform), not baked
      // into the data -- these fields keep their natural case.
      kind: 'rank', title: 'ranked', tier: 'Platinum 5', points: '3,041 RP',
      sub: 'MAX: Platinum 4 · 3,175 RP',
    })
    expect(ranks[1].tier).toBe('Copper 3')
  })
  it('emits a tiles row per board with K/D and W/L tones', () => {
    const cards = structuredCards('rank?', live('stats', rows))
    const tiles = cards.filter((c) => c.kind === 'tiles')
    expect(tiles[0].title).toBe('ranked')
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
  it('two-player comparison: keeps both players\' ranked rows instead of one overwriting the other', () => {
    const comparisonRows = [
      { board: 'ranked', season_id: 42, rank_points: 3041, max_rank_points: 3175, kills: 130, deaths: 124, wins: 19, losses: 23, player: 'GreasyJam' },
      { board: 'ranked', season_id: 42, rank_points: 2100, max_rank_points: 2200, kills: 60, deaths: 90, wins: 8, losses: 15, player: 'Xquiset' },
    ]
    const cards = structuredCards('who is better, GreasyJam or Xquiset?', live('stats', comparisonRows))
    const ranks = cards.filter((c) => c.kind === 'rank')
    expect(ranks).toHaveLength(2)
    expect(ranks.map((c) => c.title)).toEqual(['GreasyJam · ranked', 'Xquiset · ranked'])
    expect(ranks[0].points).toBe('3,041 RP')
    expect(ranks[1].points).toBe('2,100 RP')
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

describe('matchMetrics', () => {
  it('K/D phrasings pick kd only', () => {
    for (const q of ['what is my k/d?', 'my KD by operator', 'most kills op']) {
      expect(matchMetrics(q)).toEqual(['kd'])
    }
  })
  it('win phrasings pick win_percent only', () => {
    for (const q of ['best win rate operator', 'winrate per op', 'which op wins most']) {
      expect(matchMetrics(q)).toEqual(['win_percent'])
    }
  })
  it('both or neither picks both', () => {
    expect(matchMetrics('kd and win rate per op')).toEqual(['kd', 'win_percent'])
    expect(matchMetrics('who is my best operator?')).toEqual(['kd', 'win_percent'])
  })
  it('"skill" phrasings do not falsely trigger kd (bounded kill regex)', () => {
    // 'skill' must not match the kill alternative; bare 'rank' must not match win either,
    // so this stays ambiguous -> both metrics.
    expect(matchMetrics('what about my skill rank')).toEqual(['kd', 'win_percent'])
    expect(matchMetrics('how skilled am I with Ace')).toEqual(['kd', 'win_percent'])
  })
  it('"killed" still matches the bounded kill regex', () => {
    expect(matchMetrics('who killed me most')).toEqual(['kd'])
  })
})

describe('live:operator_stats', () => {
  const rows = [
    { operator: 'Osa', side: 'Attacker', kd: 1.06, win_percent: 50.0, headshot_percent: 29.4, kills: 17, deaths: 16, matches_played: 24 },
    { operator: 'Kaid', side: 'Defender', kd: 1.5, win_percent: 73.7, headshot_percent: 46.7, kills: 15, deaths: 10, matches_played: 19 },
    { operator: 'Twitch', side: 'Attacker', kd: 0.62, win_percent: 56.3, headshot_percent: 0.0, kills: 8, deaths: 13, matches_played: 16 },
  ]
  const result = { source: 'live', rows, error: null, live_meta: { stat_type: 'operator_stats' } }

  it('kd question → one K/D bars card sorted desc, plus table', () => {
    const cards = structuredCards('kd by operator?', result)
    const bars = cards.filter((c) => c.kind === 'bars')
    expect(bars).toHaveLength(1)
    expect(bars[0].title).toBe('K/D')
    expect(bars[0].rows[0]).toEqual({ label: 'Kaid', value: 1.5, display: '1.5' })
    expect(cards.at(-1).kind).toBe('table')
  })
  it('ambiguous question → both bars cards', () => {
    const cards = structuredCards('best operator?', result)
    expect(cards.filter((c) => c.kind === 'bars').map((c) => c.title)).toEqual(['K/D', 'WIN RATE'])
  })
  it('caps bars at top 10 by metric', () => {
    const many = Array.from({ length: 30 }, (_, i) => ({
      operator: `Op${i}`, side: 'Attacker', kd: i / 10, win_percent: 50,
      headshot_percent: 10, kills: i, deaths: 10, matches_played: 5,
    }))
    const cards = structuredCards('kd?', { ...result, rows: many })
    expect(cards.find((c) => c.kind === 'bars').rows).toHaveLength(10)
  })
  it('two-player comparison: qualifies bar labels and adds a player table column when operators overlap', () => {
    const comparisonRows = [
      { operator: 'Kaid', side: 'Defender', kd: 1.5, win_percent: 73.7, headshot_percent: 46.7, kills: 15, deaths: 10, matches_played: 19, player: 'GreasyJam' },
      { operator: 'Kaid', side: 'Defender', kd: 0.8, win_percent: 40.0, headshot_percent: 20.0, kills: 8, deaths: 10, matches_played: 12, player: 'Xquiset' },
    ]
    const cards = structuredCards('kd by operator, GreasyJam vs Xquiset?', { ...result, rows: comparisonRows })
    const bars = cards.find((c) => c.kind === 'bars')
    expect(bars.rows.map((r) => r.label)).toEqual(['Kaid (GreasyJam)', 'Kaid (Xquiset)'])
    const table = cards.find((c) => c.kind === 'table')
    expect(table.columns).toContain('PLAYER')
  })
})

describe('live:season_history', () => {
  // Trimmed to 13 significant digits -- the full 17-digit value a real API might send loses
  // precision as a JS number literal (eslint's no-loss-of-precision), and this fixture doesn't
  // need more precision than that to exercise the 2-decimal table rounding below.
  const DAYBREAK_KD = 1.209631728845
  const rows = [
    { season: 30, season_name: 'Daybreak', playlist: 'ranked', matches_played: 91, matches_won: 54, matches_lost: 37, kd_ratio: DAYBREAK_KD, rank_points: 3600, max_rank_points: 3903 },
    { season: 29, season_name: 'Prep Phase', playlist: 'ranked', matches_played: 13, matches_won: 6, matches_lost: 7, kd_ratio: 1.02, rank_points: 1500, max_rank_points: 1625 },
  ]
  const result = { source: 'live', rows, error: null, live_meta: { stat_type: 'season_history' } }

  it('emits separate RP and K/D line cards (no shared dual axis), sorted by season ascending, plus table', () => {
    const cards = structuredCards('am I improving?', result)
    const lines = cards.filter((c) => c.kind === 'line')
    expect(lines).toHaveLength(2)
    const rp = lines.find((c) => c.title === 'RANK POINTS')
    const kd = lines.find((c) => c.title === 'K/D RATIO')
    expect(rp.x).toEqual(['Prep Phase', 'Daybreak'])
    expect(rp.series).toEqual([{ name: 'RP', values: [1500, 3600] }])
    expect(kd.x).toEqual(['Prep Phase', 'Daybreak'])
    expect(kd.series).toEqual([{ name: 'K/D', values: [1.02, DAYBREAK_KD] }])
    const table = cards.find((c) => c.kind === 'table')
    expect(table.columns).toEqual(['SEASON NAME', 'PLAYLIST', 'KD RATIO', 'RANK POINTS', 'MATCHES WON', 'MATCHES LOST'])
  })

  it('rounds kd_ratio to 2 decimals in the table without touching the K/D line series', () => {
    const cards = structuredCards('am I improving?', result)
    const kd = cards.find((c) => c.kind === 'line' && c.title === 'K/D RATIO')
    expect(kd.series[0].values).toEqual([1.02, DAYBREAK_KD])
    const table = cards.find((c) => c.kind === 'table')
    // rows are in the same (sorted-ascending-by-season) order as the line's x axis:
    // index 0 = Prep Phase (kd_ratio 1.02), index 1 = Daybreak (kd_ratio DAYBREAK_KD -> '1.21')
    expect(table.rows[1][2]).toBe('1.21')
    expect(table.rows[0][2]).toBe('1.02')
  })
})

describe('replay_match_history', () => {
  const rows = [
    { match_id: 'a', played_at: '2026-07-11', map: 'Border', mode: 'QuickMatchBomb', blue_score: 3, orange_score: 0, rounds_played: 3, kills: 1, deaths: 1, shots_fired: 28, shots_hit: 1, shot_accuracy_pct: 3.6 },
    { match_id: 'b', played_at: '2026-07-10', map: 'Chalet', mode: 'QuickMatchBomb', blue_score: 2, orange_score: 3, rounds_played: 5, kills: 6, deaths: 4, shots_fired: 60, shots_hit: 12, shot_accuracy_pct: 20.0 },
  ]
  const result = { source: 'replay_match_history', rows, error: null }

  it('emits a summary tiles strip and a match table with a score column', () => {
    const cards = structuredCards('last 2 matches?', result)
    const tiles = cards.find((c) => c.kind === 'tiles')
    expect(tiles.tiles).toEqual([
      { label: 'MATCHES', value: '2', tone: undefined },
      { label: 'KILLS', value: '7', tone: undefined },
      { label: 'DEATHS', value: '5', tone: undefined },
      { label: 'K/D', value: '1.40', tone: undefined },
    ])
    const table = cards.find((c) => c.kind === 'table')
    expect(table.columns).toEqual(['MAP', 'MODE', 'SCORE', 'KILLS', 'DEATHS', 'ACCURACY'])
    expect(table.rows[0]).toEqual(['Border', 'QuickMatchBomb', '3–0', '1', '1', '3.6%'])
  })
})

describe('replay_match_detail', () => {
  const detail = {
    match_id: 'a', played_at: '2026-07-11', map: 'Border', mode: 'QuickMatchBomb',
    blue_score: 3, orange_score: 0,
    rounds: [
      { round_number: 0, side: 'Attacker', operator: 'Osa', primary_weapon: 'Mk 14 EBR', secondary_weapon: 'RG15', kills: 1, deaths: 1, shots_fired: 28, shots_hit: 1, shot_accuracy_pct: 3.6, headshots: 1, headshot_pct: 100.0, is_clutch: false },
      { round_number: 1, side: 'Defender', operator: 'Azami', primary_weapon: 'ACS12', secondary_weapon: 'D-50', kills: 0, deaths: 0, shots_fired: 0, shots_hit: 0, shot_accuracy_pct: 0.0, headshots: 0, headshot_pct: 0.0, is_clutch: false },
      { round_number: 2, side: 'Defender', operator: 'Lesion', primary_weapon: 'T-5 SMG', secondary_weapon: 'Q-929', kills: 0, deaths: 0, shots_fired: 0, shots_hit: 0, shot_accuracy_pct: 0.0, headshots: 0, headshot_pct: 0.0, is_clutch: false },
    ],
    engagements: [
      { round_number: 0, player_a: 'GreasyJam', player_b: 'WonderWaffles16', first_shooter: 'GreasyJam', winner: 'GreasyJam', outcome: 'shooter_won_no_return_fire', is_trade: false },
      { round_number: 0, player_a: 'xXnice_NinjaXx', player_b: 'GreasyJam', first_shooter: 'xXnice_NinjaXx', winner: 'xXnice_NinjaXx', outcome: 'shooter_won_after_return_fire', is_trade: false },
    ],
    play_by_play: ['GreasyJam eliminated WonderWaffles16', 'xXnice_NinjaXx eliminated GreasyJam'],
  }
  const result = { source: 'replay_match_detail', rows: [], match_detail: detail, error: null }

  it('emits headline tiles without a W/L claim', () => {
    const cards = structuredCards('how did I do?', result)
    const headline = cards[0]
    expect(headline.kind).toBe('tiles')
    expect(headline.title).toBe('Border · QuickMatchBomb')
    expect(headline.tiles).toEqual([
      { label: 'FINAL', value: '3–0', tone: undefined },
      { label: 'K/D', value: '1/1', tone: undefined },
      { label: 'ACCURACY', value: '3.6%', tone: undefined },
      { label: 'CLUTCHES', value: '0', tone: undefined },
    ])
  })
  it('emits grouped per-round kills-vs-deaths bars with 1-based labels', () => {
    const cards = structuredCards('how did I do?', result)
    const bars = cards.find((c) => c.kind === 'bars')
    expect(bars.x).toEqual(['R1', 'R2', 'R3'])
    expect(bars.series).toEqual([
      { name: 'Kills', values: [1, 0, 0] },
      { name: 'Deaths', values: [1, 0, 0] },
    ])
  })
  it('emits engagement-outcome tiles', () => {
    const cards = structuredCards('how did I do?', result)
    const outcomes = cards.filter((c) => c.kind === 'tiles')[1]
    expect(outcomes.title).toBe('ENGAGEMENT OUTCOMES')
    expect(outcomes.tiles).toEqual([
      { label: 'SHOOTER WON NO RETURN FIRE', value: '1', tone: undefined },
      { label: 'SHOOTER WON AFTER RETURN FIRE', value: '1', tone: undefined },
    ])
  })
  it('emits a 1-based round-detail table', () => {
    const cards = structuredCards('how did I do?', result)
    const table = cards.find((c) => c.kind === 'table')
    expect(table.columns).toEqual(['ROUND', 'SIDE', 'OPERATOR', 'WEAPON', 'K/D', 'HS%', 'ACC%', 'CLUTCH'])
    expect(table.rows[0]).toEqual(['R1', 'ATK', 'Osa', 'Mk 14 EBR', '1/1', '100%', '3.6%', '—'])
    expect(table.rows[1]).toEqual(['R2', 'DEF', 'Azami', 'ACS12', '0/0', '0%', '0%', '—'])
  })
  it('emits a flat play-by-play feed', () => {
    const cards = structuredCards('how did I do?', result)
    const feed = cards.find((c) => c.kind === 'feed')
    expect(feed.title).toBe('PLAY-BY-PLAY')
    expect(feed.items).toEqual(detail.play_by_play)
  })
  it('skips the feed card when play_by_play is empty, keeps the rest', () => {
    const bare = { ...detail, play_by_play: [] }
    const cards = structuredCards('q', { ...result, match_detail: bare })
    expect(cards.find((c) => c.kind === 'feed')).toBeUndefined()
    expect(cards.find((c) => c.kind === 'table')).toBeDefined()
  })
})
