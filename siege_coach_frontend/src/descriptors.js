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
  const byBoard = new Map()
  for (const row of result.rows) {
    if (row.board == null || row.rank_points == null) continue
    const seen = byBoard.get(row.board)
    if (!seen || (row.season_id ?? 0) > (seen.season_id ?? 0)) byBoard.set(row.board, row)
  }
  const cards = []
  for (const [board, r] of byBoard) {
    const title = String(board).toUpperCase()
    const maxTier = r.max_rank_points != null ? tierFromRankPoints(r.max_rank_points) : null
    cards.push({
      kind: 'rank',
      title,
      tier: tierFromRankPoints(r.rank_points),
      points: `${fmtNumber(r.rank_points)} RP`,
      sub: maxTier ? `MAX: ${maxTier.toUpperCase()} · ${fmtNumber(r.max_rank_points)} RP` : undefined,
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
  const cards = []
  for (const metric of matchMetrics(question)) {
    const withMetric = rows.filter((r) => typeof r[metric] === 'number')
    if (withMetric.length < 2) continue
    if (new Set(withMetric.map((r) => r[metric])).size < 2) continue
    cards.push({
      kind: 'bars',
      title: METRIC_TITLES[metric],
      rows: withMetric
        .map((r) => ({ label: r.operator, value: r[metric], display: String(r[metric]) }))
        .sort((a, b) => b.value - a.value)
        .slice(0, MAX_BAR_ROWS),
    })
  }
  cards.push(descriptorTable(rows, [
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
  const kd = rows.map((r) => r.kd_ratio ?? null)
  const rp = rows.map((r) => r.rank_points ?? null)
  if (rows.length >= 2 && (kd.some((v) => v !== null) || rp.some((v) => v !== null))) {
    const series = []
    if (kd.some((v) => v !== null)) series.push({ name: 'K/D', values: kd })
    if (rp.some((v) => v !== null)) series.push({ name: 'RP', values: rp })
    cards.push({
      kind: 'line',
      title: 'SEASON TREND',
      x: rows.map((r) => r.season_name ?? `S${r.season}`),
      series,
    })
  }
  cards.push(descriptorTable(rows, [
    'season_name', 'playlist', 'kd_ratio', 'rank_points', 'matches_won', 'matches_lost',
  ]))
  return cards
}

const DESCRIPTORS = {
  'live:stats': statsCards,
  'live:account_info': accountInfoCards,
  'live:playtime': playtimeCards,
  'live:ban_status': banStatusCards,
  'live:operator_stats': operatorStatsCards,
  'live:season_history': seasonHistoryCards,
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

export { DESCRIPTORS }
