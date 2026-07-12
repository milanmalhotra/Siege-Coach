// src/descriptors.js
import { tierFromRankPoints } from './rankTiers.js'
import { fmtNumber, kdRatio } from './vizFormat.js'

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

const DESCRIPTORS = {
  'live:stats': statsCards,
  'live:account_info': accountInfoCards,
  'live:playtime': playtimeCards,
  'live:ban_status': banStatusCards,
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
