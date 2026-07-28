// src/descriptors.js
import { tierFromRankPoints } from './rankTiers.js'
import { fmtNumber, kdRatio, prettyLabel } from './vizFormat.js'

// Helper: build a tile, or null when the row lacks the field (nulls are filtered out
// by the caller so a missing field shrinks the row instead of rendering a dash tile).
function tile(label, value, tone) {
  if (value === null || value === undefined) return null
  return { label, value: String(value), tone }
}

function tilesCard(title, tiles) {
  const present = tiles.filter(Boolean)
  return present.length ? { kind: 'tiles', title, tiles: present } : null
}

function statsCards(question, result) {
  // Keyed by (board, player) rather than board alone -- a bare board key means a two-player
  // comparison's second player silently overwrites the first whenever both share a board
  // (e.g. both "ranked"), with no indication anything was dropped (issue #135).
  const byKey = new Map()
  for (const row of result.rows) {
    if (row.board == null || row.rank_points == null) continue
    const key = `${row.board}::${row.player ?? ''}`
    const seen = byKey.get(key)
    if (!seen || (row.season_id ?? 0) > (seen.season_id ?? 0)) byKey.set(key, row)
  }
  const multiPlayer = new Set([...byKey.values()].map((r) => r.player)).size > 1
  const cards = []
  for (const r of byKey.values()) {
    const board = r.board
    // Uppercase display is a CSS concern (.rajdhani on the title, text-transform on .rank-sub),
    // not something baked into the data here -- both classes uppercase visually either way.
    const seasonSuffix = r.season_name ? ` · ${r.season_name}` : ''
    const title = multiPlayer && r.player
      ? `${r.player} · ${String(board)}${seasonSuffix}`
      : `${String(board)}${seasonSuffix}`
    const maxTier = r.max_rank_points != null ? tierFromRankPoints(r.max_rank_points) : null
    cards.push({
      kind: 'rank',
      title,
      tier: tierFromRankPoints(r.rank_points),
      points: `${fmtNumber(r.rank_points)} RP`,
      // "SEASON MAX", not "MAX" -- max_rank_points is this season's peak, not a lifetime best
      // (issue #153).
      sub: maxTier ? `SEASON MAX: ${maxTier} · ${fmtNumber(r.max_rank_points)} RP` : undefined,
    })
    cards.push(tilesCard(title, [
      r.kills != null && r.deaths != null ? tile('K/D', kdRatio(r.kills, r.deaths).toFixed(2)) : null,
      tile('KILLS', r.kills != null ? fmtNumber(r.kills) : null),
      tile('DEATHS', r.deaths != null ? fmtNumber(r.deaths) : null),
      tile('WINS', r.wins != null ? fmtNumber(r.wins) : null, 'good'),
      tile('LOSSES', r.losses != null ? fmtNumber(r.losses) : null, 'bad'),
    ]))
  }
  return cards
}

function accountInfoCards(question, result) {
  const r = result.rows[0] ?? {}
  return [tilesCard(undefined, [
    tile('LEVEL', r.level != null ? fmtNumber(r.level) : null),
    tile('XP', r.xp != null ? fmtNumber(r.xp) : null),
    Array.isArray(r.platforms) && r.platforms.length
      ? tile('PLATFORMS', r.platforms.join(', '))
      : null,
  ])]
}

function playtimeCards(question, result) {
  const r = result.rows[0] ?? {}
  return [tilesCard(undefined, [
    tile('HOURS PLAYED', r.total_hours_played != null ? fmtNumber(r.total_hours_played) : null),
    tile('OPERATORS PLAYED', r.operator_count != null ? fmtNumber(r.operator_count) : null),
  ])]
}

function banStatusCards(question, result) {
  const r = result.rows[0] ?? {}
  if (r.is_banned === undefined) return [null]
  return [tilesCard(undefined, [
    tile('STATUS', r.is_banned ? 'BANNED' : 'CLEAN', r.is_banned ? 'bad' : 'good'),
    r.ban_count ? tile('BANS', fmtNumber(r.ban_count)) : null,
    r.most_recent_ban_date ? tile('LAST BAN', r.most_recent_ban_date) : null,
  ])]
}

const MAX_BAR_ROWS = 10
const METRIC_TITLES = { kd: 'K/D', win_percent: 'WIN RATE' }

export function matchMetrics(question) {
  const q = question.toLowerCase()
  const wantsKd = /\bk\/?d\b|\bkills?\b|\bkilled\b/.test(q)
  const wantsWr = /win\s?-?rate|win\s?%|win\s?percent|\bwins?\b/.test(q)
  if (wantsKd && !wantsWr) return ['kd']
  if (wantsWr && !wantsKd) return ['win_percent']
  return ['kd', 'win_percent']
}

function descriptorTable(rows, columns) {
  const present = columns.filter((c) => rows.some((r) => r[c] !== undefined))
  if (!present.length) return null
  return {
    kind: 'table',
    title: 'DETAILS',
    columns: present.map(prettyLabel),
    rows: rows.slice(0, 8).map((r) =>
      present.map((c) => (r[c] === null || r[c] === undefined ? '—' : String(r[c]))),
    ),
  }
}

function operatorStatsCards(question, result) {
  const rows = result.rows.filter((r) => r.operator !== undefined)
  if (!rows.length) return [null]
  // A two-player comparison can have both players' rows for the same operator; without
  // disambiguation the bars/table can't tell them apart (issue #135).
  const multiPlayer = new Set(rows.map((r) => r.player)).size > 1
  const cards = []
  for (const metric of matchMetrics(question)) {
    const withMetric = rows.filter((r) => typeof r[metric] === 'number')
    if (withMetric.length < 2) continue
    if (new Set(withMetric.map((r) => r[metric])).size < 2) continue
    cards.push({
      kind: 'bars',
      title: METRIC_TITLES[metric],
      rows: withMetric
        .map((r) => ({
          label: multiPlayer && r.player ? `${r.operator} (${r.player})` : r.operator,
          value: r[metric],
          display: String(r[metric]),
        }))
        .sort((a, b) => b.value - a.value)
        .slice(0, MAX_BAR_ROWS),
    })
  }
  cards.push(descriptorTable(rows, [
    ...(multiPlayer ? ['player'] : []),
    'operator', 'side', 'kd', 'win_percent', 'headshot_percent', 'matches_played',
  ]))
  return cards
}

function seasonHistoryCards(question, result) {
  const rows = result.rows
    .filter((r) => r.season !== undefined)
    .sort((a, b) => a.season - b.season)
  if (!rows.length) return [null]
  const cards = []
  const x = rows.map((r) => r.season_name ?? `S${r.season}`)
  const rp = rows.map((r) => r.rank_points ?? null)
  const kd = rows.map((r) => r.kd_ratio ?? null)
  // Two single-series cards, not one dual-axis card -- independently auto-scaled axes on one
  // chart can visually fabricate correlation between series on very different scales (issue #136).
  if (rows.length >= 2 && rp.some((v) => v !== null)) {
    cards.push({ kind: 'line', title: 'RANK POINTS', x, series: [{ name: 'RP', values: rp }] })
  }
  if (rows.length >= 2 && kd.some((v) => v !== null)) {
    cards.push({ kind: 'line', title: 'K/D RATIO', x, series: [{ name: 'K/D', values: kd }] })
  }
  const tableRows = rows.map((r) => ({
    ...r,
    kd_ratio: r.kd_ratio != null ? Math.round(r.kd_ratio * 100) / 100 : r.kd_ratio,
  }))
  cards.push(descriptorTable(tableRows, [
    'season_name', 'playlist', 'kd_ratio', 'rank_points', 'matches_won', 'matches_lost',
  ]))
  return cards
}

function matchHistoryCards(question, result) {
  const rows = result.rows.filter((r) => r.map !== undefined)
  if (!rows.length) return [null]
  const kills = rows.reduce((s, r) => s + (r.kills ?? 0), 0)
  const deaths = rows.reduce((s, r) => s + (r.deaths ?? 0), 0)
  const cards = [tilesCard(undefined, [
    tile('MATCHES', fmtNumber(rows.length)),
    tile('KILLS', fmtNumber(kills)),
    tile('DEATHS', fmtNumber(deaths)),
    tile('K/D', kdRatio(kills, deaths).toFixed(2)),
  ])]
  cards.push({
    kind: 'table',
    title: 'MATCHES',
    columns: ['MAP', 'MODE', 'SCORE', 'KILLS', 'DEATHS', 'ACCURACY'],
    rows: rows.slice(0, 8).map((r) => [
      String(r.map ?? '—'),
      String(r.mode ?? '—'),
      `${r.blue_score ?? '—'}–${r.orange_score ?? '—'}`,
      String(r.kills ?? '—'),
      String(r.deaths ?? '—'),
      r.shot_accuracy_pct != null ? `${r.shot_accuracy_pct}%` : '—',
    ]),
  })
  return cards
}

function matchDetailCards(question, result) {
  const d = result.match_detail
  if (!d || !Array.isArray(d.rounds) || !d.rounds.length) return [null]
  const rounds = d.rounds
  const kills = rounds.reduce((s, r) => s + (r.kills ?? 0), 0)
  const deaths = rounds.reduce((s, r) => s + (r.deaths ?? 0), 0)
  const fired = rounds.reduce((s, r) => s + (r.shots_fired ?? 0), 0)
  const hit = rounds.reduce((s, r) => s + (r.shots_hit ?? 0), 0)
  const clutches = rounds.filter((r) => r.is_clutch).length
  const accuracy = fired > 0 ? Math.round((hit / fired) * 1000) / 10 : 0

  const cards = [
    tilesCard(`${String(d.map ?? '')} · ${String(d.mode ?? '')}`, [
      tile('FINAL', `${d.blue_score ?? '—'}–${d.orange_score ?? '—'}`),
      tile('K/D', `${kills}/${deaths}`),
      tile('ACCURACY', `${accuracy}%`),
      tile('CLUTCHES', fmtNumber(clutches)),
    ]),
    {
      kind: 'bars',
      title: 'KILLS VS DEATHS BY ROUND',
      x: rounds.map((r) => `R${r.round_number + 1}`),
      series: [
        { name: 'Kills', values: rounds.map((r) => r.kills ?? 0) },
        { name: 'Deaths', values: rounds.map((r) => r.deaths ?? 0) },
      ],
    },
  ]

  if (Array.isArray(d.engagements) && d.engagements.length) {
    const counts = new Map()
    for (const e of d.engagements) {
      if (!e.outcome) continue
      counts.set(e.outcome, (counts.get(e.outcome) ?? 0) + 1)
    }
    cards.push(tilesCard('ENGAGEMENT OUTCOMES',
      [...counts].map(([outcome, n]) => tile(prettyLabel(outcome), fmtNumber(n)))))
  }

  cards.push({
    kind: 'table',
    title: 'ROUND DETAIL',
    columns: ['ROUND', 'SIDE', 'OPERATOR', 'WEAPON', 'K/D', 'HS%', 'ACC%', 'CLUTCH'],
    rows: rounds.map((r) => [
      `R${r.round_number + 1}`,
      r.side === 'Attacker' ? 'ATK' : 'DEF',
      String(r.operator ?? '—'),
      String(r.primary_weapon ?? '—'),
      `${r.kills ?? 0}/${r.deaths ?? 0}`,
      r.headshot_pct != null ? `${Math.round(r.headshot_pct)}%` : '—',
      r.shot_accuracy_pct != null ? `${r.shot_accuracy_pct}%` : '—',
      r.is_clutch ? '✓' : '—',
    ]),
  })

  if (Array.isArray(d.play_by_play) && d.play_by_play.length) {
    cards.push({ kind: 'feed', title: 'PLAY-BY-PLAY', items: d.play_by_play })
  }
  return cards
}

const DESCRIPTORS = {
  'live:stats': statsCards,
  'live:account_info': accountInfoCards,
  'live:playtime': playtimeCards,
  'live:ban_status': banStatusCards,
  'live:operator_stats': operatorStatsCards,
  'live:season_history': seasonHistoryCards,
  'replay_match_history': matchHistoryCards,
  'replay_match_detail': matchDetailCards,
}

export function structuredCards(question, result) {
  const key = result.source === 'live'
    ? `live:${result.live_meta?.stat_type}`
    : result.source
  const builder = DESCRIPTORS[key]
  if (!builder) return null
  const cards = builder(question, result).filter(Boolean)
  return cards.length ? cards : null
}
