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
    { board: 'ranked', season_id: 40, rank: 20, rank_points: 2900, max_rank_points: 3000, kills: 90, deaths: 100, wins: 10, losses: 12 },
    { board: 'ranked', season_id: 41, season_name: 'Silent Hunt', rank: 22, rank_points: 3041, max_rank_points: 3175, kills: 130, deaths: 124, wins: 19, losses: 23 },
    { board: 'casual', season_id: 41, season_name: 'Silent Hunt', rank: 0, rank_points: 1200, max_rank_points: 1300, kills: 50, deaths: 40, wins: 6, losses: 4 },
  ]
  it('emits one rank card per board using the latest season', () => {
    const cards = structuredCards('what is my rank?', live('stats', rows))
    const ranks = cards.filter((c) => c.kind === 'rank')
    expect(ranks).toHaveLength(2)
    expect(ranks[0]).toMatchObject({
      kind: 'rank', title: 'ranked · Silent Hunt', tier: 'Platinum 5', points: '3,041 RP',
      sub: 'SEASON MAX: Platinum 4 · 3,175 RP',
    })
    expect(ranks[0].iconUrl).toMatch(/ranked_icons_old\/platinum-5\.png/)
    expect(ranks[1].tier).toBe('Copper 3')
  })

  // Issue #216: "how far off is Diamond?" was unanswerable from the card alone even though
  // every threshold needed to compute it already ships to the browser.
  it('carries progress-to-next-tier on the rank card', () => {
    const cards = structuredCards('what is my rank?', live('stats', rows))
    const ranks = cards.filter((c) => c.kind === 'rank')
    expect(ranks[0].progress).toEqual({ nextLabel: 'EMERALD', rpToNext: 459, progressPct: 8 })
    expect(ranks[1].progress).toEqual({ nextLabel: 'BRONZE', rpToNext: 300, progressPct: 40 })
  })

  it('omits progress for Champions (no next tier) and Unranked (no tier at all)', () => {
    const edgeRows = [
      { board: 'ranked', season_id: 42, rank_points: 4650, max_rank_points: 4650, kills: 1, deaths: 1, wins: 1, losses: 1 },
      { board: 'casual', season_id: 42, rank_points: 0, max_rank_points: 0, kills: 1, deaths: 1, wins: 1, losses: 1 },
    ]
    const ranks = structuredCards('rank?', live('stats', edgeRows)).filter((c) => c.kind === 'rank')
    expect(ranks[0].progress).toBeNull()
    expect(ranks[1].progress).toBeNull()
  })
  it('emits a tiles row per board with K/D and W/L tones', () => {
    const cards = structuredCards('rank?', live('stats', rows))
    const tiles = cards.filter((c) => c.kind === 'tiles')
    expect(tiles[0].title).toBe('ranked · Silent Hunt')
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

  it('season_id >= 42 uses the new rank badge set and Champion-band text', () => {
    const newSeasonRows = [
      { board: 'ranked', season_id: 42, rank_points: 4650, max_rank_points: 4650, kills: 10, deaths: 5, wins: 3, losses: 1 },
    ]
    const cards = structuredCards('rank?', live('stats', newSeasonRows))
    const rank = cards.find((c) => c.kind === 'rank')
    expect(rank.tier).toBe('Champions 4')
    expect(rank.iconUrl).toMatch(/ranked_icons_new\/champion-4\.png/)
    expect(rank.sub).toBe('SEASON MAX: Champions 4 · 4,650 RP')
  })
})

// Issue #215: a "who's better" comparison answered from career rollup rows (no board, no
// rank_points) fell through to the fallback K/D bar pair -- one metric standing in for a
// multi-dimensional verdict.
describe('live:stats career comparison', () => {
  const careerRows = [
    { player: 'GreasyJam', playlist: 'overall', scope: 'career', kills: 1000, deaths: 800, wins: 120, losses: 100, kd_ratio: 1.25, matches_played: 220 },
    { player: 'Xquiset', playlist: 'overall', scope: 'career', kills: 900, deaths: 900, wins: 100, losses: 120, kd_ratio: 1.0, matches_played: 240 },
  ]

  it('renders a multi-metric compare panel with per-row leader emphasis', () => {
    const cards = structuredCards("who's better, GreasyJam or Xquiset?", live('stats', careerRows))
    const compare = cards.find((c) => c.kind === 'compare')
    expect(compare.title).toBe('CAREER COMPARISON')
    expect(compare.players).toEqual(['GreasyJam', 'Xquiset'])
    expect(compare.metrics).toEqual([
      { label: 'K/D', values: [1.25, 1.0], displays: ['1.25', '1.00'], leader: 0 },
      { label: 'WIN RATE', values: [54.5, 45.5], displays: ['54.5%', '45.5%'], leader: 0 },
      // MATCHES is context, not a contest -- never gets a leader even when values differ.
      { label: 'MATCHES', values: [220, 240], displays: ['220', '240'], leader: null },
    ])
  })

  it('prefers each player\'s overall rollup row over playlist-specific career rows', () => {
    const rows = [
      { player: 'GreasyJam', playlist: 'ranked', scope: 'career', kills: 10, deaths: 20, wins: 1, losses: 3, kd_ratio: 0.5, matches_played: 4 },
      ...careerRows,
    ]
    const compare = structuredCards('who is better?', live('stats', rows))
      .find((c) => c.kind === 'compare')
    expect(compare.metrics[0].values).toEqual([1.25, 1.0])
  })

  it('omits a metric row when either player lacks its fields', () => {
    const rows = [
      { player: 'GreasyJam', playlist: 'overall', scope: 'career', kd_ratio: 1.25 },
      { player: 'Xquiset', playlist: 'overall', scope: 'career', kd_ratio: 1.0, wins: 100, losses: 120, matches_played: 240 },
    ]
    const compare = structuredCards('who is better?', live('stats', rows))
      .find((c) => c.kind === 'compare')
    expect(compare.metrics.map((m) => m.label)).toEqual(['K/D'])
  })

  it('emits no compare card for a single-player career answer', () => {
    expect(structuredCards('how good am I overall?', live('stats', [careerRows[0]]))).toBeNull()
  })

  // Issue #218: the deterministic verdict-line pattern generalized beyond rate-comparison.
  it('verdict names the player leading on more ranked metrics (MATCHES excluded from the count)', () => {
    const compare = structuredCards("who's better, GreasyJam or Xquiset?", live('stats', careerRows))
      .find((c) => c.kind === 'compare')
    expect(compare.verdict).toBe('GreasyJam leads on 2 of 2 metrics.')
  })

  it('verdict says "Even" when the ranked-metric lead is tied', () => {
    const tiedRows = [
      // GreasyJam leads K/D (1.25 > 1.0); Xquiset leads win rate (60% > 40%) -- 1-1.
      { player: 'GreasyJam', playlist: 'overall', scope: 'career', kd_ratio: 1.25, wins: 40, losses: 60, matches_played: 100 },
      { player: 'Xquiset', playlist: 'overall', scope: 'career', kd_ratio: 1.0, wins: 60, losses: 40, matches_played: 100 },
    ]
    const compare = structuredCards('who is better?', live('stats', tiedRows))
      .find((c) => c.kind === 'compare')
    expect(compare.verdict).toBe('Even across 2 ranked metrics.')
  })

  it('omits the verdict when no ranked metric survives the null-value filter', () => {
    const matchesOnly = [
      { player: 'GreasyJam', playlist: 'overall', scope: 'career', matches_played: 220 },
      { player: 'Xquiset', playlist: 'overall', scope: 'career', matches_played: 240 },
    ]
    const compare = structuredCards('who is better?', live('stats', matchesOnly))
      .find((c) => c.kind === 'compare')
    expect(compare.metrics.map((m) => m.label)).toEqual(['MATCHES'])
    expect(compare.verdict).toBeUndefined()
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
  // Issue #222: xp: 0 next to a real LEVEL is r6data's placeholder for missing data, not a
  // truthful "zero XP" -- suppressed the same way rank_points: 0 means Unranked (issue #178).
  it('account_info omits the XP tile when r6data sends the 0 placeholder', () => {
    const cards = structuredCards('level?', live('account_info', [
      { level: 161, xp: 0, platforms: ['uplay'] },
    ]))
    expect(cards[0].tiles.map((t) => t.label)).toEqual(['LEVEL', 'PLATFORMS'])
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
  it('win phrasings pick both win rates, never one unlabeled "win rate"', () => {
    for (const q of ['best win rate operator', 'winrate per op', 'which op wins most']) {
      expect(matchMetrics(q)).toEqual(['round_win_percent', 'match_win_percent'])
    }
  })
  it('both or neither picks every metric', () => {
    expect(matchMetrics('kd and win rate per op')).toEqual(['kd', 'round_win_percent', 'match_win_percent'])
    expect(matchMetrics('who is my best operator?')).toEqual(['kd', 'round_win_percent', 'match_win_percent'])
  })
  it('"skill" phrasings do not falsely trigger kd (bounded kill regex)', () => {
    // 'skill' must not match the kill alternative; bare 'rank' must not match win either,
    // so this stays ambiguous -> every metric.
    expect(matchMetrics('what about my skill rank')).toEqual(['kd', 'round_win_percent', 'match_win_percent'])
    expect(matchMetrics('how skilled am I with Ace')).toEqual(['kd', 'round_win_percent', 'match_win_percent'])
  })
  it('"killed" still matches the bounded kill regex', () => {
    expect(matchMetrics('who killed me most')).toEqual(['kd'])
  })
})

describe('live:operator_stats', () => {
  const rows = [
    { operator: 'Osa', side: 'Attacker', kd: 1.06, round_win_percent: 50.0, match_win_percent: 44.1, headshot_percent: 29.4, kills: 17, deaths: 16, rounds_played: 31, matches_played: 24 },
    { operator: 'Kaid', side: 'Defender', kd: 1.5, round_win_percent: 73.7, match_win_percent: 68.4, headshot_percent: 46.7, kills: 15, deaths: 10, rounds_played: 26, matches_played: 19 },
    { operator: 'Twitch', side: 'Attacker', kd: 0.62, round_win_percent: 56.3, match_win_percent: 50.0, headshot_percent: 0.0, kills: 8, deaths: 13, rounds_played: 21, matches_played: 16 },
  ]
  const result = { source: 'live', rows, error: null, live_meta: { stat_type: 'operator_stats' } }

  it('kd question → one K/D bars card sorted desc, plus table', () => {
    const cards = structuredCards('kd by operator?', result)
    const bars = cards.filter((c) => c.kind === 'bars')
    expect(bars).toHaveLength(1)
    expect(bars[0].title).toBe('K/D')
    expect(bars[0].rows[0]).toMatchObject({ label: 'Kaid', value: 1.5, display: '1.5' })
    expect(bars[0].rows[0].icon).toMatch(/kaid\.svg/)
    expect(cards.at(-1).kind).toBe('table')
  })
  it('operator table gets an icon column pointing at the operator column', () => {
    const cards = structuredCards('kd by operator?', result)
    const table = cards.find((c) => c.kind === 'table')
    expect(table.columns[table.iconColumn]).toBe('OPERATOR')
    expect(table.icons[0]).toMatch(/osa\.svg/) // rows[0] in the fixture is Osa (table isn't sorted)
  })
  it('formats the percent columns with % but leaves kd (not a percentage) alone (issue #145)', () => {
    const cards = structuredCards('kd by operator?', result)
    const table = cards.find((c) => c.kind === 'table')
    expect(table.columns).toEqual([
      'OPERATOR', 'SIDE', 'KD', 'ROUND WIN RATE', 'MATCH WIN RATE',
      'HEADSHOT PERCENT', 'ROUNDS ON THIS OP', 'MATCHES WITH THIS OP',
    ])
    expect(table.rows[0]).toEqual(['Osa', 'Attacker', '1.06', '50%', '44.1%', '29.4%', '31', '24'])
  })
  it('table carries both win rates and both play counts so any quoted number is reconcilable (issue #299)', () => {
    const cards = structuredCards('compare my Osa and my Kaid side by side', result)
    const table = cards.find((c) => c.kind === 'table')
    expect(table.columns).toContain('ROUND WIN RATE')
    expect(table.columns).toContain('MATCH WIN RATE')
    expect(table.columns).toContain('ROUNDS ON THIS OP')
    expect(table.columns).toContain('MATCHES WITH THIS OP')
    expect(table.columns).not.toContain('WIN RATE')
  })
  it('ambiguous question → one bars card per metric, each naming its denominator', () => {
    const cards = structuredCards('best operator?', result)
    expect(cards.filter((c) => c.kind === 'bars').map((c) => c.title))
      .toEqual(['K/D', 'ROUND WIN RATE', 'MATCH WIN RATE'])
  })
  it('bar values carry the same units as the table cell for the same number', () => {
    const bars = structuredCards('best operator?', result).filter((c) => c.kind === 'bars')
    expect(bars.find((c) => c.title === 'ROUND WIN RATE').rows[0].display).toBe('73.7%')
    expect(bars.find((c) => c.title === 'MATCH WIN RATE').rows[0].display).toBe('68.4%')
    expect(bars.find((c) => c.title === 'K/D').rows[0].display).toBe('1.5')
  })
  it('caps bars at top 10 by metric', () => {
    const many = Array.from({ length: 30 }, (_, i) => ({
      operator: `Op${i}`, side: 'Attacker', kd: i / 10, round_win_percent: 50,
      match_win_percent: 50, headshot_percent: 10, kills: i, deaths: 10,
      rounds_played: 7, matches_played: 5,
    }))
    const cards = structuredCards('kd?', { ...result, rows: many })
    expect(cards.find((c) => c.kind === 'bars').rows).toHaveLength(10)
  })
  it('two-player comparison: qualifies bar labels and adds a player table column when operators overlap', () => {
    const comparisonRows = [
      { operator: 'Kaid', side: 'Defender', kd: 1.5, round_win_percent: 73.7, match_win_percent: 68.4, headshot_percent: 46.7, kills: 15, deaths: 10, rounds_played: 26, matches_played: 19, player: 'GreasyJam' },
      { operator: 'Kaid', side: 'Defender', kd: 0.8, round_win_percent: 40.0, match_win_percent: 33.3, headshot_percent: 20.0, kills: 8, deaths: 10, rounds_played: 15, matches_played: 12, player: 'Xquiset' },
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
    // Issue #142: RP alone doesn't say "I crossed into Platinum" -- tierLines marks every
    // tier threshold the plotted 1500-3600 range actually spans. K/D has no such notion.
    expect(rp.tierLines).toEqual([
      { label: 'BRONZE', value: 1500 }, { label: 'SILVER', value: 2000 },
      { label: 'GOLD', value: 2500 }, { label: 'PLATINUM', value: 3000 },
      { label: 'EMERALD', value: 3500 },
    ])
    expect(kd.tierLines).toBeUndefined()
    // Issue #221: kd_ratio/rank_points are dropped from the table when both line charts
    // render above it -- repeating already-plotted numbers padded the panel.
    const table = cards.find((c) => c.kind === 'table')
    expect(table.columns).toEqual(['SEASON NAME', 'PLAYLIST', 'MATCHES WON', 'MATCHES LOST'])
    // seasonHistoryCards() calls descriptorTable() without iconColumn/iconFor -- the table
    // must stay byte-identical to pre-icon behavior, no icon fields at all (issue #152).
    expect(table.iconColumn).toBeUndefined()
    expect(table.icons).toBeUndefined()
  })

  it('keeps kd_ratio/rank_points in the table, rounded, when no chart renders for them (single season, issue #221)', () => {
    const singleRow = [rows[1]] // Prep Phase only: kd_ratio 1.02, rank_points 1500
    const cards = structuredCards('am I improving?', { ...result, rows: singleRow })
    expect(cards.find((c) => c.kind === 'line')).toBeUndefined()
    const table = cards.find((c) => c.kind === 'table')
    expect(table.columns).toEqual(['SEASON NAME', 'PLAYLIST', 'KD RATIO', 'RANK POINTS', 'MATCHES WON', 'MATCHES LOST'])
    expect(table.rows[0][2]).toBe('1.02')
  })

  it('ignores a null rank_points season when computing tierLines range', () => {
    const withGap = [
      rows[0],
      { season: 28, season_name: 'No Rank Data', playlist: 'ranked',
        matches_played: 5, matches_won: 2, matches_lost: 3, kd_ratio: 1.0, rank_points: null },
      rows[1],
    ]
    const cards = structuredCards('am I improving?', { ...result, rows: withGap })
    const rp = cards.find((c) => c.kind === 'line' && c.title === 'RANK POINTS')
    // Same 1500-3600 span as the null-free case -- the null season must not widen or
    // collapse the range (e.g. by treating null as 0).
    expect(rp.tierLines[0]).toEqual({ label: 'BRONZE', value: 1500 })
    expect(rp.tierLines.at(-1)).toEqual({ label: 'EMERALD', value: 3500 })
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
    expect(table.columns).toEqual(['MAP', 'MODE', 'RESULT', 'SCORE', 'KILLS', 'DEATHS', 'ACCURACY'])
    // Issue #220: rows.played_at differs by day (Jul 11 vs Jul 10), so this now groups into
    // two single-match day headers instead of one flat table.
    expect(table.groups[0].rows[0]).toEqual(['Border', 'QuickMatchBomb', '—', '3–0', '1', '1', '3.6%'])
  })

  // Issue #140: "how did my last matches go" is a win/loss question -- the player shouldn't
  // have to decode blue–orange scores from memory.
  it('shows a toned W/L result per match and a RECORD tile when won is known', () => {
    const wonRows = [
      { ...rows[0], won: true },
      { ...rows[1], won: false },
      { match_id: 'c', map: 'Bank', mode: 'Bomb', kills: 2, deaths: 2, won: null },
    ]
    const cards = structuredCards('last 3 matches?', {
      source: 'replay_match_history', rows: wonRows, error: null,
    })
    const table = cards.find((c) => c.kind === 'table')
    // tones/toneColumn stay flat/global (position across every shown match, not per-group)
    // even though rows are now grouped by day (issue #220).
    expect(table.groups.flatMap((g) => g.rows).map((r) => r[2])).toEqual(['W', 'L', '—'])
    expect(table.toneColumn).toBe(2)
    expect(table.tones).toEqual(['good', 'bad', null])
    const tiles = cards.find((c) => c.kind === 'tiles')
    expect(tiles.tiles[1]).toEqual({ label: 'RECORD', value: '1–1', tone: undefined })
    // This fixture's third match has no result, so the record covers 2 of the 3 shown and
    // says so, on the tile strip and in the verdict.
    expect(tiles.tiles[2]).toEqual({ label: 'NO RESULT', value: '1', tone: undefined })
    // Issue #218: the deterministic verdict-line pattern generalized to match-history tiles.
    expect(tiles.verdict).toBe('Won 1 of 2 with a recorded result, 1 without, 1.29 K/D.')
  })

  // Issue #304: a single-round fragment has no result, so it counts toward MATCHES but not
  // toward RECORD. The panel has to account for the gap rather than show two denominators
  // side by side and let the player work out which one is missing a match.
  it('accounts for matches with no recorded result beside the record', () => {
    const calypso = [
      { match_id: 'f', played_at: '2026-07-18T16:35:20Z', map: 'Calypso Casino', mode: 'Bomb', blue_score: 0, orange_score: 0, rounds_played: 1, kills: 0, deaths: 0, won: null },
      { match_id: 'b', played_at: '2026-07-17T23:48:57Z', map: 'Calypso Casino', mode: 'Bomb', blue_score: 3, orange_score: 5, rounds_played: 8, kills: 7, deaths: 7, shot_accuracy_pct: 13.25, won: false },
      { match_id: 'a', played_at: '2026-07-17T21:38:10Z', map: 'Calypso Casino', mode: 'QuickMatchBomb', blue_score: 1, orange_score: 3, rounds_played: 4, kills: 1, deaths: 3, shot_accuracy_pct: 14.29, won: false },
    ]
    const tiles = structuredCards('how do I do on Calypso Casino?', {
      source: 'replay_match_history', rows: calypso, error: null,
    }).find((c) => c.kind === 'tiles')
    expect(tiles.tiles.slice(0, 3)).toEqual([
      { label: 'MATCHES', value: '3', tone: undefined },
      { label: 'RECORD', value: '0–2', tone: undefined },
      { label: 'NO RESULT', value: '1', tone: undefined },
    ])
    expect(tiles.verdict).toBe('Won 0 of 2 with a recorded result, 1 without, 0.80 K/D.')
  })

  it('omits the RECORD tile and the verdict when no match has a known result', () => {
    const tiles = structuredCards('last 2 matches?', result).find((c) => c.kind === 'tiles')
    expect(tiles.tiles.map((t) => t.label)).toEqual(['MATCHES', 'KILLS', 'DEATHS', 'K/D'])
    expect(tiles.verdict).toBeUndefined()
  })

  // Issue #210: tiles, table, and their labels must all describe the same set of matches.
  it('labels an untruncated, unfiltered answer as covering all matches', () => {
    const cards = structuredCards('how have my matches gone?', result)
    expect(cards.find((c) => c.kind === 'tiles').title).toBe('ALL 2 MATCHES')
    expect(cards.find((c) => c.kind === 'table').title).toBe('MATCHES')
  })

  it('labels tiles with the resolved filter from history_meta', () => {
    const filtered = {
      ...result,
      history_meta: {
        requested_count: 2, mode: 'ranked', map: null,
        date_phrase: 'last week', total_matches: 2,
      },
    }
    const tiles = structuredCards('last 2 ranked matches last week?', filtered)
      .find((c) => c.kind === 'tiles')
    expect(tiles.title).toBe('LAST 2 MATCHES · RANKED · LAST WEEK')
  })

  it('scopes tiles to the shown rows and marks truncation on both cards', () => {
    const many = Array.from({ length: 10 }, (_, i) => ({
      match_id: `m${i}`, map: 'Border', mode: 'RankedBomb', blue_score: 3, orange_score: 1,
      kills: 2, deaths: 1, shot_accuracy_pct: 25.0,
    }))
    const cards = structuredCards('how have my matches gone?', {
      source: 'replay_match_history', rows: many, error: null,
      history_meta: {
        requested_count: null, mode: null, map: null,
        date_phrase: null, total_matches: 10,
      },
    })
    const tiles = cards.find((c) => c.kind === 'tiles')
    expect(tiles.title).toBe('LAST 8 OF 10 MATCHES')
    expect(tiles.tiles[0]).toEqual({ label: 'MATCHES', value: '8', tone: undefined })
    expect(tiles.tiles[1]).toEqual({ label: 'KILLS', value: '16', tone: undefined })
    const table = cards.find((c) => c.kind === 'table')
    expect(table.title).toBe('MATCHES · SHOWING 8 OF 10')
    expect(table.groups.flatMap((g) => g.rows)).toHaveLength(8)
  })

  // Issue #220: "how did my sessions go" has no visual concept of a session -- group rows
  // under day headers with a per-day W/L + K/D aggregate.
  describe('day grouping', () => {
    const multiDay = [
      { match_id: 'a', played_at: '2026-08-10T20:00:00Z', map: 'Border', mode: 'Bomb', blue_score: 4, orange_score: 2, kills: 5, deaths: 3, won: true, shot_accuracy_pct: 30.0 },
      { match_id: 'b', played_at: '2026-08-10T18:00:00Z', map: 'Chalet', mode: 'Bomb', blue_score: 1, orange_score: 4, kills: 2, deaths: 6, won: false, shot_accuracy_pct: 20.0 },
      { match_id: 'c', played_at: '2026-08-09T21:00:00Z', map: 'Oregon', mode: 'Bomb', blue_score: 4, orange_score: 1, kills: 4, deaths: 2, won: true, shot_accuracy_pct: 40.0 },
    ]

    it('groups same-day matches under one header with a W/L + K/D aggregate', () => {
      const table = structuredCards('how did my sessions go?', {
        source: 'replay_match_history', rows: multiDay, error: null,
      }).find((c) => c.kind === 'table')
      expect(table.groups).toHaveLength(2)
      expect(table.groups[0].label).toBe('AUG 10, 2026 · 1-1 · 0.78 K/D')
      expect(table.groups[0].rows).toHaveLength(2)
      expect(table.groups[1].label).toBe('AUG 9, 2026 · 1-0 · 2.00 K/D')
      expect(table.groups[1].rows).toHaveLength(1)
    })

    it('omits the W/L portion of a day header when no match that day has a known result', () => {
      const noResult = multiDay.map((r) => ({ ...r, won: undefined }))
      const table = structuredCards('how did my sessions go?', {
        source: 'replay_match_history', rows: noResult, error: null,
      }).find((c) => c.kind === 'table')
      expect(table.groups[0].label).toBe('AUG 10, 2026 · 0.78 K/D')
    })

    it('buckets a match with no parseable played_at into its own DATE UNKNOWN group', () => {
      const rowsWithGap = [
        multiDay[0],
        { match_id: 'z', map: 'Bank', mode: 'Bomb', kills: 1, deaths: 1, won: null },
      ]
      const table = structuredCards('how did my sessions go?', {
        source: 'replay_match_history', rows: rowsWithGap, error: null,
      }).find((c) => c.kind === 'table')
      expect(table.groups.at(-1).label).toBe('DATE UNKNOWN · 1.00 K/D')
      expect(table.groups.at(-1).rows).toHaveLength(1)
    })
  })
})

const ROUND_TABS_RESULT = {
  source: 'replay_match_detail',
  highlight_round: 1,
  match_detail: {
    match_id: 'm1', username: 'GreasyJam', map: 'Clubhouse', mode: 'Bomb',
    blue_score: 4, orange_score: 3,
    played_at: '2026-08-08T20:00:00Z', duration_minutes: 22.5, times_last_alive: 1,
    rounds: [
      {
        round_number: 0,
        attack: [
          { username: 'GreasyJam', operator: 'Ace', kills: 2, deaths: 1, headshots: 1,
            headshot_pct: 4.76, shot_accuracy_pct: 28.4, shots_fired: 74, shots_hit: 21,
            primary_weapon: 'R4-C', is_clutch: false, rank_points_at_match: 3100 },
          { username: 'Teammate', operator: 'Thermite', kills: 4, deaths: 0, headshots: 3,
            headshot_pct: 50, shot_accuracy_pct: 60, shots_fired: 10, shots_hit: 6,
            primary_weapon: '556XI', is_clutch: false },
        ],
        defense: [
          { username: 'Foe1', operator: 'Bandit', kills: 0, deaths: 1, headshots: 0,
            headshot_pct: 0, shot_accuracy_pct: 10, shots_fired: 10, shots_hit: 1,
            primary_weapon: 'MP7', is_clutch: false },
        ],
        kill_feed: [
          { type: 'kill', text: 'GreasyJam killed Foe1', time_in_seconds: 81,
            actor_operator: 'Ace',
            killer: 'GreasyJam', target: 'Foe1',
            killer_operator: 'Ace', kill_cause: 'R4-C', kill_cause_confirmed: true,
            target_operator: 'Bandit' },
          { type: 'kill', text: 'GreasyJam killed Foe2', time_in_seconds: 70,
            actor_operator: 'Ace',
            killer: 'GreasyJam', target: 'Foe2',
            killer_operator: 'Ace', kill_cause: 'NITRO CELL', kill_cause_confirmed: true,
            target_operator: 'Bandit' },
          { type: 'kill', text: 'GreasyJam killed Foe3', time_in_seconds: 65,
            actor_operator: 'Ace',
            killer: 'GreasyJam', target: 'Foe3',
            killer_operator: 'Ace', kill_cause: 'R4-C', kill_cause_confirmed: false,
            target_operator: 'Bandit' },
          { type: 'plant', text: 'GreasyJam planted the bomb', time_in_seconds: 63,
            actor_operator: 'Ace' },
        ],
      },
      {
        round_number: 1,
        round_won: false,
        attack: [
          { username: 'GreasyJam', operator: 'Ash', kills: 0, deaths: 1, headshots: 0,
            headshot_pct: 0, shot_accuracy_pct: 12, shots_fired: 25, shots_hit: 3,
            primary_weapon: 'R4-C', is_clutch: true },
        ],
        defense: [],
        kill_feed: [],
      },
    ],
  },
}

describe('matchDetailCards round-tabs', () => {
  it('emits one round-tabs card carrying every round', () => {
    const cards = structuredCards('how did my last match go?', ROUND_TABS_RESULT)
    const tabs = cards.find((c) => c.kind === 'round-tabs')

    expect(tabs).toBeDefined()
    expect(tabs.wide).toBe(true)
    expect(tabs.rounds.map((r) => r.label)).toEqual(['R1', 'R2'])
    // Issue #143: each round tab carries the asked player's round result so the tab strip
    // doubles as a win/loss strip. Round 0's fixture has no round_won -> null, never a guess.
    expect(tabs.rounds.map((r) => r.won)).toEqual([null, false])
    expect(tabs.rounds[0].attack).toEqual([
      ['GreasyJam', 'Ace', '2/1', '50%', '28.4%', 'R4-C'],
      ['Teammate', 'Thermite', '4/0', '75%', '60%', '556XI'],
    ])
    expect(tabs.rounds[0].defense).toEqual([
      ['Foe1', 'Bandit', '0/1', '—', '10%', 'MP7'],
    ])
    expect(tabs.rounds[0].killFeed).toEqual([
      { type: 'kill', text: 'GreasyJam killed Foe1', clock: '1:21',
        actorOperatorIcon: expect.stringMatching(/ace\.svg/),
        actorOperatorLabel: 'Ace',
        killer: 'GreasyJam', target: 'Foe1',
        killerOperatorIcon: expect.stringMatching(/ace\.svg/),
        killerOperatorLabel: 'Ace',
        causeIcon: expect.stringMatching(/r4c\.svg/),
        causeLabel: 'R4-C',
        causeConfirmed: true,
        targetOperatorIcon: expect.stringMatching(/bandit\.svg/),
        targetOperatorLabel: 'Bandit' },
      // A gadget cause resolves to the scraped gadget set, not the weapon set.
      { type: 'kill', text: 'GreasyJam killed Foe2', clock: '1:10',
        actorOperatorIcon: expect.stringMatching(/ace\.svg/),
        actorOperatorLabel: 'Ace',
        killer: 'GreasyJam', target: 'Foe2',
        killerOperatorIcon: expect.stringMatching(/ace\.svg/),
        killerOperatorLabel: 'Ace',
        causeIcon: expect.stringMatching(/nitrocell\.png/),
        causeLabel: 'NITRO CELL',
        causeConfirmed: true,
        targetOperatorIcon: expect.stringMatching(/bandit\.svg/),
        targetOperatorLabel: 'Bandit' },
      // An unconfirmed cause still renders an icon, but says so in the label.
      { type: 'kill', text: 'GreasyJam killed Foe3', clock: '1:05',
        actorOperatorIcon: expect.stringMatching(/ace\.svg/),
        actorOperatorLabel: 'Ace',
        killer: 'GreasyJam', target: 'Foe3',
        killerOperatorIcon: expect.stringMatching(/ace\.svg/),
        killerOperatorLabel: 'Ace',
        causeIcon: expect.stringMatching(/r4c\.svg/),
        causeLabel: 'R4-C (weapon not confirmed)',
        causeConfirmed: false,
        targetOperatorIcon: expect.stringMatching(/bandit\.svg/),
        targetOperatorLabel: 'Bandit' },
      { type: 'plant', text: 'GreasyJam planted the bomb', clock: '1:03',
        actorOperatorIcon: expect.stringMatching(/ace\.svg/),
        actorOperatorLabel: 'Ace' },
    ])
  })

  it('carries the engagements of each round with clock, text and caption', () => {
    const detail = JSON.parse(JSON.stringify(ROUND_TABS_RESULT))
    detail.match_detail.rounds[0].origin = 195
    detail.match_detail.rounds[0].engagements = [{
      id: 7, killer: 'Mxagic', victim: 'GreasyJam', kill_t: 42.0, first_shooter: 'Mxagic',
      outcome: 'lost', headshot: true, kill_cause: 'R4-C', kill_cause_confirmed: true,
      clip: { start_t: 37, end_t: 43 }, facts: {}, caption: 'You saw them first.',
    }]
    const tabs = structuredCards('what happened?', detail).find((c) => c.kind === 'round-tabs')
    // origin - kill_t is the countdown clock the kill feed shows, not elapsed time
    expect(tabs.rounds[0].engagements).toEqual([{
      id: 7, killer: 'Mxagic', victim: 'GreasyJam', clock: '2:33',
      text: 'Mxagic killed GreasyJam (headshot, R4-C)', firstShooter: 'Mxagic',
      caption: 'You saw them first.', clip: { start_t: 37, end_t: 43 },
    }])
    expect(tabs.rounds[1].engagements).toEqual([])
  })

  it('hedges an unconfirmed kill cause in the engagement text, like the kill feed does', () => {
    const detail = JSON.parse(JSON.stringify(ROUND_TABS_RESULT))
    detail.match_detail.rounds[0].origin = 195
    detail.match_detail.rounds[0].engagements = [{
      id: 7, killer: 'Mxagic', victim: 'GreasyJam', kill_t: 42.0, first_shooter: 'Mxagic',
      outcome: 'lost', headshot: true, kill_cause: 'R4-C', kill_cause_confirmed: false,
      clip: { start_t: 37, end_t: 43 }, facts: {}, caption: 'You saw them first.',
    }]
    const tabs = structuredCards('what happened?', detail).find((c) => c.kind === 'round-tabs')
    expect(tabs.rounds[0].engagements[0].text).toBe(
      'Mxagic killed GreasyJam (headshot, R4-C (weapon not confirmed))')
  })

  it('falls back to the elapsed clock when the round carries no origin', () => {
    const detail = JSON.parse(JSON.stringify(ROUND_TABS_RESULT))
    detail.match_detail.rounds[0].engagements = [{
      id: 7, killer: 'Mxagic', victim: 'GreasyJam', kill_t: 42.0, first_shooter: null,
      outcome: 'lost', headshot: false, kill_cause: null, kill_cause_confirmed: false,
      clip: { start_t: 37, end_t: 43 }, facts: {}, caption: null,
    }]
    const tabs = structuredCards('what happened?', detail).find((c) => c.kind === 'round-tabs')
    expect(tabs.rounds[0].engagements[0].clock).toBe('0:42')
    // neither a headshot nor a resolved cause means no empty parenthetical
    expect(tabs.rounds[0].engagements[0].text).toBe('Mxagic killed GreasyJam')
  })

  it('carries the real round_number of each round, not its array index', () => {
    // get_match_detail drops rounds with no operator-stat rows, so a sparse match's array
    // index is not the round_number the replay endpoint is fetched by.
    const detail = JSON.parse(JSON.stringify(ROUND_TABS_RESULT))
    detail.match_detail.rounds[1].round_number = 2
    const tabs = structuredCards('what happened?', detail).find((c) => c.kind === 'round-tabs')
    expect(tabs.rounds.map((r) => r.roundNumber)).toEqual([0, 2])
    expect(tabs.rounds.map((r) => r.label)).toEqual(['R1', 'R3'])
  })

  it('carries a parallel operator-icon array per side, aligned with the row order', () => {
    const cards = structuredCards('how did my last match go?', ROUND_TABS_RESULT)
    const tabs = cards.find((c) => c.kind === 'round-tabs')
    expect(tabs.columns[1]).toBe('OPERATOR') // RoundTabs.jsx derives its icon column from this
    expect(tabs.rounds[0].attackIcons).toHaveLength(tabs.rounds[0].attack.length)
    expect(tabs.rounds[0].attackIcons[0]).toMatch(/ace\.svg/)
    expect(tabs.rounds[0].attackIcons[1]).toMatch(/thermite\.svg/)
    expect(tabs.rounds[0].defenseIcons).toHaveLength(tabs.rounds[0].defense.length)
    expect(tabs.rounds[0].defenseIcons[0]).toMatch(/bandit\.svg/)
  })

  it('carries a parallel rank-icon array per side, aligned with the row order', () => {
    const cards = structuredCards('how did my last match go?', ROUND_TABS_RESULT)
    const tabs = cards.find((c) => c.kind === 'round-tabs')
    expect(tabs.columns[0]).toBe('PLAYER') // RoundTabs.jsx derives its rank-icon column from this
    expect(tabs.rounds[0].attackRankIcons).toHaveLength(tabs.rounds[0].attack.length)
    expect(tabs.rounds[0].attackRankIcons[0]).toMatch(/ranked_icons_new\/platinum-4\.png/)
    expect(tabs.rounds[0].attackRankIcons[1]).toBeNull() // no rank_points_at_match -> no icon,
    // NEVER the Unranked badge -- see the Global Constraints note on this exact distinction.
    expect(tabs.rounds[0].attackRankLabels[0]).toBe('Platinum 4 (rank after this match)')
    expect(tabs.rounds[0].attackRankLabels[1]).toBeNull()
  })

  it('renders the Unranked badge for a real 0 rank_points_at_match, not a missing-data null', () => {
    const result = {
      ...ROUND_TABS_RESULT,
      match_detail: {
        ...ROUND_TABS_RESULT.match_detail,
        rounds: [{
          ...ROUND_TABS_RESULT.match_detail.rounds[0],
          attack: [{ ...ROUND_TABS_RESULT.match_detail.rounds[0].attack[0], rank_points_at_match: 0 }],
        }],
      },
    }
    const cards = structuredCards('how did my last match go?', result)
    const tabs = cards.find((c) => c.kind === 'round-tabs')
    expect(tabs.rounds[0].attackRankIcons[0]).toMatch(/unranked\.png/)
  })

  it('keeps an empty side empty rather than inventing rows', () => {
    const cards = structuredCards('how did my last match go?', ROUND_TABS_RESULT)
    const tabs = cards.find((c) => c.kind === 'round-tabs')
    expect(tabs.rounds[1].defense).toEqual([])
    expect(tabs.rounds[1].defenseIcons).toEqual([])
    expect(tabs.rounds[1].defenseRankIcons).toEqual([])
    expect(tabs.rounds[1].defenseRankLabels).toEqual([])
    expect(tabs.rounds[1].killFeed).toEqual([])
  })

  // The scoreboard should highlight the asked player's row.
  it('carries the asked player as focalUsername for row highlighting', () => {
    const cards = structuredCards('how did my last match go?', ROUND_TABS_RESULT)
    const tabs = cards.find((c) => c.kind === 'round-tabs')
    expect(tabs.focalUsername).toBe('GreasyJam')
  })

  it('resolves highlightRoundIndex from highlight_round\'s round_number', () => {
    const cards = structuredCards('how did my last match go?', ROUND_TABS_RESULT)
    const tabs = cards.find((c) => c.kind === 'round-tabs')
    // highlight_round: 1 is the fixture's second round (round_number 1), array index 1.
    expect(tabs.highlightRoundIndex).toBe(1)
  })

  it('defaults highlightRoundIndex to 0 when highlight_round is absent or unmatched', () => {
    const noHighlight = { ...ROUND_TABS_RESULT, highlight_round: null }
    expect(structuredCards('how did my last match go?', noHighlight)
      .find((c) => c.kind === 'round-tabs').highlightRoundIndex).toBe(0)

    const unmatched = { ...ROUND_TABS_RESULT, highlight_round: 99 }
    expect(structuredCards('how did my last match go?', unmatched)
      .find((c) => c.kind === 'round-tabs').highlightRoundIndex).toBe(0)
  })

  it('always opens on round index 0 regardless of highlight_round (issue #344)', () => {
    const cards = structuredCards('how did my last match go?', ROUND_TABS_RESULT)
    const tabs = cards.find((c) => c.kind === 'round-tabs')
    // ROUND_TABS_RESULT's highlight_round: 1 would have resolved to index 1 under the old
    // behavior; this pins that the initial tab is always 0 regardless.
    expect(tabs.activeRoundIndex).toBe(0)
  })

  it('omits focalUsername when no username scopes the match (no tiles either)', () => {
    const noUsername = {
      ...ROUND_TABS_RESULT,
      match_detail: { ...ROUND_TABS_RESULT.match_detail, username: undefined },
    }
    const tabs = structuredCards('how did that match go?', noUsername)
      .find((c) => c.kind === 'round-tabs')
    expect(tabs.focalUsername).toBeNull()
  })

  it('scopes the summary tiles to the asked player, not the whole lobby', () => {
    const cards = structuredCards('how did my last match go?', ROUND_TABS_RESULT)
    const tiles = cards.find((c) => c.kind === 'tiles')

    // GreasyJam alone is 2+0 kills / 1+1 deaths -- NOT the lobby's 6 kills.
    expect(tiles.tiles.find((t) => t.label === 'K/D').value).toBe('2/2')
  })

  it('carries times_last_alive, played-ago, and duration tiles from the backend', () => {
    const cards = structuredCards('how did my last match go?', ROUND_TABS_RESULT)
    const tiles = cards.find((c) => c.kind === 'tiles')

    expect(tiles.tiles.find((t) => t.label === 'TIMES LAST ALIVE').value).toBe('1')
    expect(tiles.tiles.find((t) => t.label === 'PLAYED')).toBeDefined()
    expect(tiles.tiles.find((t) => t.label === 'DURATION').value).toBe('23 min')
  })

  it('omits PLAYED and DURATION tiles when the backend field is missing', () => {
    const result = {
      ...ROUND_TABS_RESULT,
      match_detail: {
        ...ROUND_TABS_RESULT.match_detail,
        played_at: undefined, duration_minutes: undefined, times_last_alive: undefined,
      },
    }
    const cards = structuredCards('how did my last match go?', result)
    const tiles = cards.find((c) => c.kind === 'tiles')

    expect(tiles.tiles.find((t) => t.label === 'PLAYED')).toBeUndefined()
    expect(tiles.tiles.find((t) => t.label === 'DURATION')).toBeUndefined()
    expect(tiles.tiles.find((t) => t.label === 'TIMES LAST ALIVE')).toBeUndefined()
  })

  it('shows no W/L badge when won is undeterminable', () => {
    const cards = structuredCards('how did my last match go?', ROUND_TABS_RESULT)
    const tiles = cards.find((c) => c.kind === 'tiles')
    const final = tiles.tiles.find((t) => t.label === 'FINAL')
    expect(final.value).toBe('4–3')
    expect(final.badge).toBeUndefined()
    expect(final.tone).toBeUndefined()
  })

  it('carries a separate green W badge when the asked player won', () => {
    const result = {
      ...ROUND_TABS_RESULT,
      match_detail: { ...ROUND_TABS_RESULT.match_detail, won: true },
    }
    const cards = structuredCards('how did my last match go?', result)
    const tiles = cards.find((c) => c.kind === 'tiles')
    const final = tiles.tiles.find((t) => t.label === 'FINAL')
    expect(final.value).toBe('4–3')
    expect(final.badge).toBe('W')
    expect(final.tone).toBe('good')
  })

  it('carries a separate red L badge when the asked player lost', () => {
    const result = {
      ...ROUND_TABS_RESULT,
      match_detail: { ...ROUND_TABS_RESULT.match_detail, won: false },
    }
    const cards = structuredCards('how did my last match go?', result)
    const tiles = cards.find((c) => c.kind === 'tiles')
    const final = tiles.tiles.find((t) => t.label === 'FINAL')
    expect(final.value).toBe('4–3')
    expect(final.badge).toBe('L')
    expect(final.tone).toBe('bad')
  })

  it('drops the player-scoped cards when the payload has no username to scope by', () => {
    const noUser = {
      ...ROUND_TABS_RESULT,
      match_detail: { ...ROUND_TABS_RESULT.match_detail, username: undefined },
    }
    const cards = structuredCards('how did my last match go?', noUser)

    // Better to show the lobby scoreboard alone than tiles silently summing all ten players.
    expect(cards.find((c) => c.kind === 'tiles')).toBeUndefined()
    expect(cards.find((c) => c.kind === 'bars')).toBeUndefined()
    expect(cards.find((c) => c.kind === 'round-tabs')).toBeDefined()
  })

  it('no longer emits the removed flat table or play-by-play feed', () => {
    const cards = structuredCards('how did my last match go?', ROUND_TABS_RESULT)
    expect(cards.find((c) => c.title === 'ROUND DETAIL')).toBeUndefined()
    expect(cards.find((c) => c.kind === 'feed')).toBeUndefined()
    expect(cards.find((c) => c.title === 'ENGAGEMENT OUTCOMES')).toBeUndefined()
  })
})

describe('replay_coaching_signal', () => {
  const replayCoaching = (rows) => ({ source: 'replay_coaching_signal', rows, error: null })

  // Issue #206: #138's ranked-all-maps acceptance criterion never shipped -- a lone
  // "Kafe, 21.4%" tile gave no sense of scale, so a ranked bars card replaces it.
  it('weakest_map: emits a ranked bars card even for a single qualifying map', () => {
    const cards = structuredCards('what is my weakest map?', replayCoaching([
      { map: 'Kafe Dostoyevsky', accuracy: 21.4, rounds: 18 },
    ]))
    expect(cards).toHaveLength(1)
    expect(cards[0]).toMatchObject({
      kind: 'bars',
      title: 'MAP ACCURACY',
      rows: [{ label: 'Kafe Dostoyevsky', value: 21.4, display: '21.4% (18 rds)', tone: 'bad' }],
    })
  })

  it('weakest_map: ranks every qualifying map descending, weakest tagged bad', () => {
    const cards = structuredCards('what is my weakest map?', replayCoaching([
      { map: 'Kafe', accuracy: 10.0, rounds: 4 },
      { map: 'Bank', accuracy: 25.0, rounds: 6 },
      { map: 'Oregon', accuracy: 60.0, rounds: 4 },
    ]))
    expect(cards[0].rows).toEqual([
      { label: 'Oregon', value: 60.0, display: '60% (4 rds)' },
      { label: 'Bank', value: 25.0, display: '25% (6 rds)' },
      { label: 'Kafe', value: 10.0, display: '10% (4 rds)', tone: 'bad' },
    ])
  })

  // Issue #282: accuracy alone ranked the map this player wins two thirds of at the bottom,
  // while the prose named a different one. The card follows the backend's composite score.
  it('weakest_map: ranks on the composite score, not accuracy, when the backend sends one', () => {
    const cards = structuredCards('what is my weakest map?', replayCoaching([
      { map: 'Calypso Casino', accuracy: 13.15, rounds: 3, win_rate: 0, matches: 2, score: 26.55 },
      { map: 'Chalet', accuracy: 10.05, rounds: 6, win_rate: 66.7, matches: 3, score: 42.31 },
      { map: 'Oregon', accuracy: 10.71, rounds: 6, win_rate: 100, matches: 2, score: 49.83 },
    ]))
    expect(cards[0].title).toBe('MAP STRENGTH')
    expect(cards[0].rows.map((r) => r.label)).toEqual(['Oregon', 'Chalet', 'Calypso Casino'])
    // Chalet has the WORST accuracy and must not be the one tagged bad.
    expect(cards[0].rows.find((r) => r.tone === 'bad').label).toBe('Calypso Casino')
    expect(cards[0].rows[0].display).toBe('100% wins · 10.71% acc')
    expect(cards[0].verdict).toContain('Weakest on Calypso Casino')
    expect(cards[0].verdict).toContain('0% wins')
  })

  it('weakest_map: falls back to accuracy for responses that carry no score', () => {
    const cards = structuredCards('what is my weakest map?', replayCoaching([
      { map: 'Kafe', accuracy: 10.0, rounds: 4 },
      { map: 'Bank', accuracy: 25.0, rounds: 6 },
    ]))
    expect(cards[0].title).toBe('MAP ACCURACY')
    expect(cards[0].rows.map((r) => r.label)).toEqual(['Bank', 'Kafe'])
  })

  it('weakest_map: tags every map tied for the minimum accuracy as bad', () => {
    const cards = structuredCards('what is my weakest map?', replayCoaching([
      { map: 'Kafe', accuracy: 10.0, rounds: 4 },
      { map: 'Bank', accuracy: 10.0, rounds: 6 },
    ]))
    expect(cards[0].rows.every((r) => r.tone === 'bad')).toBe(true)
  })

  // Issue #218: the deterministic verdict-line pattern generalized to the weakest-map card.
  it('weakest_map: verdict names the weakest map (backend rows are already ascending)', () => {
    const cards = structuredCards('what is my weakest map?', replayCoaching([
      { map: 'Kafe', accuracy: 10.0, rounds: 4 },
      { map: 'Oregon', accuracy: 60.0, rounds: 8 },
    ]))
    expect(cards[0].verdict).toBe('Weakest on Kafe: 10% accuracy across 4 rounds.')
  })

  it('first_shooter_win_rate: emits a rate-comparison card with correct verdict', () => {
    const cards = structuredCards('what is my gunfight win rate?', replayCoaching([
      {
        shot_first_win_rate: 71.43, shot_first_engagements: 84,
        not_shot_first_win_rate: 38.2, not_shot_first_engagements: 66,
      },
    ]))
    expect(cards).toHaveLength(1)
    expect(cards[0]).toMatchObject({
      kind: 'rate-comparison',
      title: 'GUNFIGHT WIN RATE',
      bars: [
        { label: 'SHOT FIRST', value: 71.43, display: '71%', sub: '84 fights' },
        { label: "DIDN'T SHOOT FIRST", value: 38.2, display: '38%', sub: '66 fights' },
      ],
      verdict: 'Shooting first wins 33 pts more often, across 150 engagements.',
    })
  })

  it('verdict delta matches the displayed rounded percentages, not the raw difference', () => {
    const cards = structuredCards('what is my gunfight win rate?', replayCoaching([
      {
        shot_first_win_rate: 71.5, shot_first_engagements: 40,
        not_shot_first_win_rate: 38.4, not_shot_first_engagements: 40,
      },
    ]))
    // raw diff is 33.1 (rounds to 33), but displayed values are 72% and 38% -- a diff of 34.
    // The verdict must agree with the displayed numbers, not the raw ones.
    expect(cards[0].bars[0].display).toBe('72%')
    expect(cards[0].bars[1].display).toBe('38%')
    expect(cards[0].verdict).toBe('Shooting first wins 34 pts more often, across 80 engagements.')
  })

  it('singular "pt" when the delta is exactly 1', () => {
    const cards = structuredCards('what is my gunfight win rate?', replayCoaching([
      {
        shot_first_win_rate: 51.4, shot_first_engagements: 40,
        not_shot_first_win_rate: 50.2, not_shot_first_engagements: 40,
      },
    ]))
    expect(cards[0].verdict).toBe('Shooting first wins 1 pt more often, across 80 engagements.')
  })

  it('positioning_approach: emits a rate-comparison card labeled HELD vs SWUNG', () => {
    const cards = structuredCards('do I hold angles or swing?', replayCoaching([
      {
        holding_win_rate: 55.0, holding_engagements: 40,
        swinging_win_rate: 44.0, swinging_engagements: 71,
      },
    ]))
    expect(cards).toHaveLength(1)
    expect(cards[0]).toMatchObject({
      kind: 'rate-comparison',
      title: 'POSITIONING APPROACH',
      bars: [
        { label: 'HELD', value: 55.0, display: '55%', sub: '40 fights' },
        { label: 'SWUNG', value: 44.0, display: '44%', sub: '71 fights' },
      ],
      verdict: 'Holding wins 11 pts more often, across 111 engagements.',
    })
  })

  // Issue #219: a 15-fight bucket rendered visually identical to a 115-fight bucket, with
  // the imbalance living only in small sub-labels -- both clear the backend's hard-floor
  // MIN_ENGAGEMENTS gate (5), so the bug isn't "not enough data to answer," it's "not
  // enough data to weigh this bucket as equally confident as the other."
  it('positioning_approach: tags a bucket under 20 engagements as low-sample and softens the verdict', () => {
    const cards = structuredCards('do I hold angles or swing?', replayCoaching([
      { holding_win_rate: 53.0, holding_engagements: 15, swinging_win_rate: 51.0, swinging_engagements: 115 },
    ]))
    const card = cards[0]
    expect(card.bars[0]).toMatchObject({ label: 'HELD', lowSample: true })
    expect(card.bars[1].lowSample).toBeUndefined()
    expect(card.verdict).toBe(
      'Holding wins 2 pts more often, across 130 engagements. Small sample on one side -- treat as provisional.')
  })

  it('does not tag or caveat when both buckets clear the low-sample threshold', () => {
    const cards = structuredCards('what is my gunfight win rate?', replayCoaching([
      { shot_first_win_rate: 71.43, shot_first_engagements: 84, not_shot_first_win_rate: 38.2, not_shot_first_engagements: 66 },
    ]))
    expect(cards[0].bars.every((b) => b.lowSample === undefined)).toBe(true)
    expect(cards[0].verdict).not.toContain('provisional')
  })

  it('caveats an even split too when one bucket is low-sample', () => {
    const cards = structuredCards('what is my gunfight win rate?', replayCoaching([
      { shot_first_win_rate: 50.0, shot_first_engagements: 10, not_shot_first_win_rate: 50.0, not_shot_first_engagements: 40 },
    ]))
    expect(cards[0].verdict).toBe(
      'Even split, across 50 engagements. Small sample on one side -- treat as provisional.')
  })

  // Issue #214: shot-accuracy trend already flowed into the evaluation LLM prompt but no
  // agent ever shaped it into rows a UI could render on its own.
  it('accuracy_trend: emits a tile per side with an arrow and good/bad tone by trend', () => {
    const cards = structuredCards("is my aim improving?", replayCoaching([
      { side: 'Attacker', accuracy: 28.4, trend: 'improving', rounds: 20 },
      { side: 'Defender', accuracy: 35.1, trend: 'declining', rounds: 15 },
    ]))
    expect(cards).toHaveLength(1)
    expect(cards[0]).toMatchObject({
      kind: 'tiles',
      title: 'ACCURACY TREND',
      tiles: [
        { label: 'ATTACKER', value: '28.4% ↑', tone: 'good' },
        { label: 'DEFENDER', value: '35.1% ↓', tone: 'bad' },
      ],
    })
  })

  it('accuracy_trend: stable gets a flat arrow and no tone', () => {
    const cards = structuredCards("is my aim improving?", replayCoaching([
      { side: 'Attacker', accuracy: 30.0, trend: 'stable', rounds: 20 },
    ]))
    expect(cards[0].tiles[0]).toEqual({ label: 'ATTACKER', value: '30% →', tone: undefined })
  })

  it('accuracy_trend: null trend (too few rounds) omits the arrow entirely', () => {
    const cards = structuredCards("is my aim improving?", replayCoaching([
      { side: 'Attacker', accuracy: 30.0, trend: null, rounds: 4 },
    ]))
    expect(cards[0].tiles[0]).toEqual({ label: 'ATTACKER', value: '30%', tone: undefined })
  })

  it('recoil_control: one tile per side, drift in degrees with the trend arrow', () => {
    const cards = structuredCards('how is my recoil control?', replayCoaching([
      { side: 'Attacker', avg_vertical_drift_deg: 5.2, avg_spread_deg: 1.5, median_first_pitch_deg: -6,
        tap_ratio: 0.25, rounds: 16, trend: 'improving', ray_coverage_pct: 90 },
      { side: 'Defender', avg_vertical_drift_deg: 7.1, avg_spread_deg: 2.0, median_first_pitch_deg: -8,
        tap_ratio: 0.3, rounds: 8, trend: 'declining', ray_coverage_pct: 90 },
    ]))
    expect(cards).toHaveLength(1)
    expect(cards[0]).toMatchObject({
      kind: 'tiles',
      title: 'RECOIL CONTROL',
      tiles: [
        { label: 'ATTACKER', value: '5.2° drift ↑', tone: 'good' },
        { label: 'DEFENDER', value: '7.1° drift ↓', tone: 'bad' },
      ],
    })
  })

  it('recoil_control: the tile shows drift magnitude, not the signed mean that can cancel to 0', () => {
    const cards = structuredCards('how is my recoil control?', replayCoaching([
      { side: 'Attacker', avg_vertical_drift_deg: 0.0, avg_abs_vertical_drift_deg: 4.5,
        rounds: 16, trend: 'improving', ray_coverage_pct: 90 },
    ]))
    expect(cards[0].tiles[0]).toEqual({ label: 'ATTACKER', value: '4.5° drift ↑', tone: 'good' })
  })

  it('recoil_control: adds a coverage tile only when attribution was thin', () => {
    const row = { side: 'Attacker', avg_vertical_drift_deg: 5.2, rounds: 16, trend: null, ray_coverage_pct: 62.5 }
    const cards = structuredCards('recoil?', replayCoaching([row]))
    expect(cards[0].tiles).toEqual([
      { label: 'ATTACKER', value: '5.2° drift', tone: undefined, badge: undefined },
      { label: 'COVERAGE', value: '62.5% of shots attributed', tone: undefined, badge: undefined },
    ])
  })

  it('recoil_control: a side with no multi-bullet bursts shows no drift value', () => {
    const cards = structuredCards('recoil?', replayCoaching([
      { side: 'Attacker', avg_vertical_drift_deg: null, rounds: 3, trend: null, ray_coverage_pct: 95 },
    ]))
    expect(cards[0].tiles).toEqual([
      { label: 'ATTACKER', value: 'taps only', tone: undefined, badge: undefined },
    ])
  })

  it('recoil_control: one spray card per weapon after the tiles, weapon as title', () => {
    const result = {
      ...replayCoaching([
        { side: 'Attacker', avg_vertical_drift_deg: 5.2, avg_abs_vertical_drift_deg: 5.6,
          rounds: 16, trend: 'improving', ray_coverage_pct: 90 },
      ]),
      spray: { min_shots: 3, weapons: [
        { weapon: 'PDW9', bursts: 46, shown: 40, avg_abs_vertical_drift_deg: 2.75,
          avg_spread_deg: 2.36, kill_bursts: 1,
          paths: [[[0, 0], [0.3, 1.1]], [[0, 0], [-0.2, 0.4]]], kills: [1, 0] },
        { weapon: 'AK-12', bursts: 29, shown: 29, avg_abs_vertical_drift_deg: 3.68,
          avg_spread_deg: 3.8, kill_bursts: 0, paths: [[[0, 0], [0, 2]]], kills: [0] },
      ] },
    }
    const cards = structuredCards('how is my recoil control?', result)
    expect(cards.map((c) => c.kind)).toEqual(['tiles', 'spray', 'spray'])
    expect(cards[1]).toEqual({
      kind: 'spray', title: 'PDW9',
      subtitle: '40 of 46 bursts, 2.8° drift, 2.4° spread, 1° is 17 cm at 10 m',
      bursts: [
        { points: [[0, 0], [0.3, 1.1]], kill: true },
        { points: [[0, 0], [-0.2, 0.4]], kill: false },
      ],
    })
    expect(cards[2].title).toBe('AK-12')
  })

  it('recoil_control: no spray card when spray is null or absent', () => {
    const rows = [{ side: 'Attacker', avg_vertical_drift_deg: 5.2, rounds: 16, trend: null, ray_coverage_pct: 90 }]
    expect(structuredCards('recoil?', { ...replayCoaching(rows), spray: null }).map((c) => c.kind)).toEqual(['tiles'])
    expect(structuredCards('recoil?', replayCoaching(rows)).map((c) => c.kind)).toEqual(['tiles'])
  })

  it('equal rates: verdict says "even" and names no winner', () => {
    const cards = structuredCards('gunfight win rate?', replayCoaching([
      {
        shot_first_win_rate: 50.0, shot_first_engagements: 40,
        not_shot_first_win_rate: 50.0, not_shot_first_engagements: 40,
      },
    ]))
    expect(cards[0].verdict).toBe('Even split, across 80 engagements.')
  })
})

it('replaces the KD-by-round bars card with a match-replay-launch card', () => {
  const result = {
    source: 'replay_match_detail',
    match_detail: {
      match_id: 'abc123',
      username: 'GreasyJam',
      map: 'Border',
      mode: 'Bomb',
      blue_score: 4,
      orange_score: 3,
      rounds: [
        {
          round_number: 0,
          attack: [{ username: 'GreasyJam', operator: 'Ace', kills: 1, deaths: 0,
                     shots_fired: 10, shots_hit: 5, is_clutch: false }],
          defense: [],
          kill_feed: [],
        },
      ],
    },
  }
  const cards = structuredCards('how did I do in my last match?', result)
  const kinds = cards.map((c) => c.kind)
  expect(kinds).not.toContain('bars')
  expect(kinds).toContain('match-replay-launch')
  const launch = cards.find((c) => c.kind === 'match-replay-launch')
  expect(launch).toMatchObject({
    match_id: 'abc123', map: 'Border', rounds_count: 1, focal_username: 'GreasyJam',
  })
})


// Issue #272: "show me the details for one of the matches" returned the whole list. Each row
// now drills down to its own match-detail answer through the normal pipeline.
describe('match-history row drilldown', () => {
  const matchRows = (rows) => ({
    source: 'replay_match_history', error: null, rows,
  })

  it('gives every match row a question naming its map and day', () => {
    const cards = structuredCards('how did my last matches go?', matchRows([
      { map: 'Border', mode: 'Bomb', won: true, kills: 7, deaths: 5,
        played_at: '2026-08-04T18:00:00Z' },
    ]))
    const table = cards.find((c) => c.kind === 'table')
    expect(table.rowActions[0]).toBe('show me the details of my Border match on Aug 4')
  })

  it('omits a year, which the date resolver rejects outright', () => {
    const cards = structuredCards('how did my last matches go?', matchRows([
      { map: 'Chalet', mode: 'Bomb', won: false, played_at: '2026-07-18T12:39:04Z' },
    ]))
    const table = cards.find((c) => c.kind === 'table')
    expect(table.rowActions[0]).not.toMatch(/20\d\d/)
  })

  it('has no action for a row it cannot identify', () => {
    const cards = structuredCards('how did my last matches go?', matchRows([
      { map: null, mode: 'Bomb', played_at: '2026-08-04T18:00:00Z' },
      { map: 'Border', mode: 'Bomb', played_at: null },
    ]))
    const table = cards.find((c) => c.kind === 'table')
    expect(table.rowActions).toEqual([null, null])
  })

  it('keeps rowActions aligned with tones across day groups', () => {
    const cards = structuredCards('how did my last matches go?', matchRows([
      { map: 'Border', mode: 'Bomb', won: true, played_at: '2026-08-04T18:00:00Z' },
      { map: 'Chalet', mode: 'Bomb', won: false, played_at: '2026-07-18T12:00:00Z' },
    ]))
    const table = cards.find((c) => c.kind === 'table')
    expect(table.rowActions).toHaveLength(table.tones.length)
    expect(table.rowActions[1]).toContain('Chalet')
  })
})

// The scoreboard's HS% sits beside K/D, where a Siege player reads it as headshots per kill.
// It is built from headshots/kills for that reason, never from headshot_pct, which the backend
// derives per shot hit (issue #300's numbers are the real match 319454b9 round 1).
describe('matchDetailCards HS% column', () => {
  const scoreboard = (attack) => {
    const cards = structuredCards('how did my last match go?', {
      source: 'replay_match_detail',
      match_detail: {
        match_id: '319454b9', username: 'GreasyJam', map: 'Skyscraper', mode: 'Bomb',
        blue_score: 4, orange_score: 2,
        rounds: [{ round_number: 0, attack, defense: [], kill_feed: [] }],
      },
    })
    return cards.find((c) => c.kind === 'round-tabs').rounds[0].attack
  }

  it('reads headshots per kill, not per shot hit', () => {
    expect(scoreboard([
      { username: 'GreasyJam', operator: 'Warden', kills: 3, deaths: 1, headshots: 1,
        shots_fired: 30, shots_hit: 11, headshot_pct: 9.09, shot_accuracy_pct: 36.67,
        primary_weapon: 'M590A1' },
      { username: 'JESUSsaves', operator: 'Glaz', kills: 2, deaths: 0, headshots: 1,
        shots_fired: 12, shots_hit: 4, headshot_pct: 25, shot_accuracy_pct: 33.33,
        primary_weapon: 'OTs-03' },
    ])).toEqual([
      ['GreasyJam', 'Warden', '3/1', '33%', '36.67%', 'M590A1'],
      ['JESUSsaves', 'Glaz', '2/0', '50%', '33.33%', 'OTs-03'],
    ])
  })

  it('shows no rate at all with zero kills, rather than a misleading 0%', () => {
    expect(scoreboard([
      { username: 'Xquiset', operator: 'Wamai', kills: 0, deaths: 1, headshots: 0,
        shots_fired: 8, shots_hit: 3, headshot_pct: 0, shot_accuracy_pct: 37.5,
        primary_weapon: 'MP5K' },
    ])[0][3]).toBe('—')
  })

  it('shows no rate when the telemetry that would count headshots is missing', () => {
    expect(scoreboard([
      { username: 'AlwaysToxic', operator: 'Zofia', kills: 1, deaths: 0, headshots: null,
        shots_fired: null, shots_hit: null, headshot_pct: null, shot_accuracy_pct: null,
        primary_weapon: 'LMG-E' },
    ])[0][3]).toBe('—')
  })
})
