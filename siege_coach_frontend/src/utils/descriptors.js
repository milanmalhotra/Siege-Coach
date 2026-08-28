// src/descriptors.js
import { rankTierAndIcon, RANKED_3_0_SEASON_ID } from './rankIcons.js'
import { tierThresholdsInRange, progressToNextTier } from './rankTiers.js'
import { operatorIconUrl } from './operatorIcons.js'
import { causeIconUrl } from './causeIcons.js'
import { fmtNumber, kdRatio, prettyLabel, fmtClock, fmtDaysAgo, fmtDuration, fmtCell } from './vizFormat.js'

// Helper: build a tile, or null when the row lacks the field (nulls are filtered out
// by the caller so a missing field shrinks the row instead of rendering a dash tile).
// badge is an optional short label (e.g. "W"/"L") rendered separately from value, in the
// tile's remaining space -- when present, `tone` colors the badge instead of the value.
function tile(label, value, tone, badge) {
  if (value === null || value === undefined) return null
  return { label, value: String(value), tone, badge }
}

function tilesCard(title, tiles) {
  const present = tiles.filter(Boolean)
  return present.length ? { kind: 'tiles', title, tiles: present } : null
}

function careerWinRate(r) {
  if (r.wins == null || r.losses == null) return null
  const total = r.wins + r.losses
  return total > 0 ? Math.round((r.wins / total) * 1000) / 10 : null
}

// ranked: false marks a context metric (how much data) rather than a contest metric (who's
// ahead) -- it never gets leader emphasis.
const COMPARE_METRICS = [
  { label: 'K/D', ranked: true,
    value: (r) => r.kd_ratio ?? (r.kills != null && r.deaths != null ? kdRatio(r.kills, r.deaths) : null),
    display: (v) => v.toFixed(2) },
  { label: 'WIN RATE', ranked: true, value: careerWinRate, display: (v) => `${v}%` },
  { label: 'MATCHES', ranked: false,
    value: (r) => r.matches_played ?? (r.wins != null && r.losses != null ? r.wins + r.losses : null),
    display: (v) => fmtNumber(v) },
]

// A "who's better" comparison answered from career rollup rows has no board/rank_points, so
// the per-board rank cards below can't represent it -- without this it fell through to the
// fallback single-metric K/D bar pair (issue #215). One row per metric, both players on a
// shared scale, leader emphasis per row.
function careerCompareCard(rows) {
  const byPlayer = new Map()
  for (const r of rows) {
    if (r.scope !== 'career' || !r.player) continue
    const seen = byPlayer.get(r.player)
    if (!seen || (seen.playlist !== 'overall' && r.playlist === 'overall')) {
      byPlayer.set(r.player, r)
    }
  }
  if (byPlayer.size < 2) return null
  const picked = [...byPlayer.values()].slice(0, 2)
  const metrics = []
  let rankedCount = 0
  const wins = [0, 0]
  for (const m of COMPARE_METRICS) {
    const values = picked.map(m.value)
    if (values.some((v) => v == null)) continue
    const leader = m.ranked && values[0] !== values[1]
      ? (values[0] > values[1] ? 0 : 1)
      : null
    metrics.push({ label: m.label, values, displays: values.map(m.display), leader })
    if (m.ranked) rankedCount++
    if (leader != null) wins[leader]++
  }
  if (!metrics.length) return null
  const card = {
    kind: 'compare',
    title: 'CAREER COMPARISON',
    players: picked.map((r) => r.player),
    metrics,
  }
  // The deterministic verdict pattern, generalized beyond rate-comparison (issue #218).
  // Only counts ranked metrics (MATCHES is context, never a contest -- see COMPARE_METRICS);
  // omitted entirely when no ranked metric survived the null-value filter above.
  if (rankedCount > 0) {
    card.verdict = wins[0] !== wins[1]
      ? `${card.players[wins[0] > wins[1] ? 0 : 1]} leads on ${Math.max(...wins)} of ${rankedCount} metrics.`
      : `Even across ${rankedCount} ranked metrics.`
  }
  return card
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
  const compare = careerCompareCard(result.rows)
  if (compare) cards.push(compare)
  for (const r of byKey.values()) {
    const board = r.board
    // Uppercase display is a CSS concern (.rajdhani on the title, text-transform on .rank-sub),
    // not something baked into the data here -- both classes uppercase visually either way.
    const seasonSuffix = r.season_name ? ` · ${r.season_name}` : ''
    const title = multiPlayer && r.player
      ? `${r.player} · ${String(board)}${seasonSuffix}`
      : `${String(board)}${seasonSuffix}`
    const rankInfo = rankTierAndIcon(r.rank_points, r.season_id)
    const maxTierText = r.max_rank_points != null
      ? rankTierAndIcon(r.max_rank_points, r.season_id).text
      : null
    cards.push({
      kind: 'rank',
      title,
      tier: rankInfo.text,
      iconUrl: rankInfo.iconUrl,
      points: `${fmtNumber(r.rank_points)} RP`,
      // "SEASON MAX", not "MAX" -- max_rank_points is this season's peak, not a lifetime best
      // (issue #153).
      sub: maxTierText ? `SEASON MAX: ${maxTierText} · ${fmtNumber(r.max_rank_points)} RP` : undefined,
      // The card's own current RP, not season max -- progress is "where am I right now,"
      // matching `tier`/`points` above (issue #216).
      progress: progressToNextTier(r.rank_points),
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
    // xp: 0 is r6data's placeholder for missing data, not a truthful "zero XP" (issue #222)
    // -- same convention as rank_points: 0 meaning Unranked, not a real Copper 5 (issue #178).
    tile('XP', r.xp ? fmtNumber(r.xp) : null),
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
const METRIC_TITLES = {
  kd: 'K/D',
  round_win_percent: 'ROUND WIN RATE',
  match_win_percent: 'MATCH WIN RATE',
}

// Both win rates, never one alone: an operator can win more rounds and fewer matches, so a
// single card titled "WIN RATE" claims more than the data supports.
const WIN_METRICS = ['round_win_percent', 'match_win_percent']

export function matchMetrics(question) {
  const q = question.toLowerCase()
  const wantsKd = /\bk\/?d\b|\bkills?\b|\bkilled\b/.test(q)
  const wantsWr = /win\s?-?rate|win\s?%|win\s?percent|\bwins?\b/.test(q)
  if (wantsKd && !wantsWr) return ['kd']
  if (wantsWr && !wantsKd) return [...WIN_METRICS]
  return ['kd', ...WIN_METRICS]
}

function descriptorTable(rows, columns, { iconColumn, iconFor, labels } = {}) {
  const present = columns.filter((c) => rows.some((r) => r[c] !== undefined))
  if (!present.length) return null
  // Whole-column values, not per-row -- fmtCell (issue #145) needs every value in a _rate
  // column to decide whether it's an anomalous 0-1 fraction that needs rescaling.
  const columnValues = Object.fromEntries(present.map((c) => [c, rows.map((r) => r[c])]))
  const card = {
    kind: 'table',
    title: 'DETAILS',
    columns: present.map((c) => labels?.[c] ?? prettyLabel(c)),
    rows: rows.slice(0, 8).map((r) =>
      present.map((c) => fmtCell(c, r[c], columnValues[c])),
    ),
  }
  if (iconColumn && iconFor && present.includes(iconColumn)) {
    card.iconColumn = present.indexOf(iconColumn)
    card.icons = rows.slice(0, 8).map((r) => iconFor(r))
  }
  return card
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
    // Same formatter as the table below, so a bar and its table cell state one number one way.
    const metricValues = withMetric.map((r) => r[metric])
    cards.push({
      kind: 'bars',
      title: METRIC_TITLES[metric],
      rows: withMetric
        .map((r) => ({
          label: multiPlayer && r.player ? `${r.operator} (${r.player})` : r.operator,
          value: r[metric],
          display: fmtCell(metric, r[metric], metricValues),
          icon: operatorIconUrl(r.operator),
        }))
        .sort((a, b) => b.value - a.value)
        .slice(0, MAX_BAR_ROWS),
    })
  }
  // Both win rates and both play counts, so whichever pair the prose quotes is on screen.
  cards.push(descriptorTable(rows, [
    ...(multiPlayer ? ['player'] : []),
    'operator', 'side', 'kd', 'round_win_percent', 'match_win_percent', 'headshot_percent',
    'rounds_played', 'matches_played',
  ], {
    iconColumn: 'operator',
    iconFor: (r) => operatorIconUrl(r.operator),
    // Both counts are scoped to the row's operator, and Siege lets you swap operator every
    // round, so these divide to ~1.2 rounds per match. Unscoped labels read as impossible.
    // Not a global override: on the career card the same keys mean the player's totals.
    labels: { rounds_played: 'ROUNDS ON THIS OP', matches_played: 'MATCHES WITH THIS OP' },
  }))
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
  const hasRpChart = rows.length >= 2 && rp.some((v) => v !== null)
  const hasKdChart = rows.length >= 2 && kd.some((v) => v !== null)
  if (hasRpChart) {
    // Issue #142: raw RP doesn't say "I crossed into Platinum" -- mark every tier threshold
    // the plotted range actually spans.
    const known = rp.filter((v) => v !== null)
    const tierLines = tierThresholdsInRange(Math.min(...known), Math.max(...known))
    cards.push({
      kind: 'line', title: 'RANK POINTS', x, series: [{ name: 'RP', values: rp }],
      ...(tierLines.length ? { tierLines } : {}),
    })
  }
  if (hasKdChart) {
    cards.push({ kind: 'line', title: 'K/D RATIO', x, series: [{ name: 'K/D', values: kd }] })
  }
  const tableRows = rows.map((r) => ({
    ...r,
    kd_ratio: r.kd_ratio != null ? Math.round(r.kd_ratio * 100) / 100 : r.kd_ratio,
  }))
  // kd_ratio/rank_points are only dropped from the table when their own line chart actually
  // rendered above it -- repeating what's already plotted pads the panel and buries the
  // table's actually-new info (playlist, matches won/lost), but a single-season answer (no
  // chart, gated on rows.length >= 2) has nowhere else to show those numbers (issue #221).
  const tableColumns = ['season_name', 'playlist',
    ...(hasKdChart ? [] : ['kd_ratio']),
    ...(hasRpChart ? [] : ['rank_points']),
    'matches_won', 'matches_lost']
  cards.push(descriptorTable(tableRows, tableColumns))
  return cards
}

const MAX_HISTORY_ROWS = 8

// The scope label for the summary tiles: which matches the numbers actually cover, plus
// the filters the backend resolved (history_meta, issue #210). Rows arrive most recent
// first, so a truncated slice is honestly "the last N".
function historyScopeTitle(meta, shownCount, totalCount) {
  const parts = []
  if (shownCount < totalCount) parts.push(`LAST ${shownCount} OF ${totalCount} MATCHES`)
  else if (meta?.requested_count) parts.push(`LAST ${shownCount} MATCHES`)
  else parts.push(`ALL ${shownCount} MATCHES`)
  if (meta?.mode) parts.push(String(meta.mode).toUpperCase())
  if (meta?.map) parts.push(String(meta.map).toUpperCase())
  if (meta?.date_phrase) parts.push(String(meta.date_phrase).toUpperCase())
  return parts.join(' · ')
}

function dayKey(playedAt) {
  const d = playedAt ? new Date(playedAt) : null
  if (!d || Number.isNaN(d.getTime())) return null
  return `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`
}

function dayLabel(playedAt) {
  return new Date(playedAt)
    .toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' })
    .toUpperCase()
}

// Groups already-truncated, most-recent-first rows by calendar day, each with a per-day
// W/L + K/D aggregate header (tracker.gg's date-grouped history pattern, issue #220) --
// "how did my sessions go" had no visual concept of a session. `formattedRows` is the
// caller's already-built table row strings, aligned 1:1 with `rows` by index -- tones/icons
// stay flat/global (position across every shown match), only the row GROUPING changes here.
// A match with no parseable played_at gets its own DATE UNKNOWN group rather than being
// silently dropped or merged into a neighboring day.
// The question a click on a match row asks, so the drilldown reuses the whole normal pipeline
// rather than a second path to match detail (issue #272). Map plus day is what the pipeline can
// actually filter on -- there is no way to ask for a match_id -- and get_match_detail() resolves
// the most recent match matching both, so a click is deterministic. Deliberately no year: an
// explicit year is rejected by date_phrases.py's trailing-year guard.
function matchDrilldownQuestion(row) {
  if (!row.map) return null
  const played = row.played_at ? new Date(row.played_at) : null
  if (!played || Number.isNaN(played.getTime())) return null
  const day = played.toLocaleDateString('en-US', { month: 'short', day: 'numeric' })
  return `show me the details of my ${row.map} match on ${day}`
}

function dayGroups(rows, formattedRows) {
  const groups = []
  let current = null
  rows.forEach((r, i) => {
    const key = dayKey(r.played_at)
    if (!current || current.key !== key) {
      current = { key, source: [], rows: [] }
      groups.push(current)
    }
    current.source.push(r)
    current.rows.push(formattedRows[i])
  })
  return groups.map((g) => {
    const kills = g.source.reduce((s, r) => s + (r.kills ?? 0), 0)
    const deaths = g.source.reduce((s, r) => s + (r.deaths ?? 0), 0)
    const wins = g.source.filter((r) => r.won === true).length
    const losses = g.source.filter((r) => r.won === false).length
    const parts = [g.key ? dayLabel(g.source[0].played_at) : 'DATE UNKNOWN']
    if (wins + losses > 0) parts.push(`${wins}-${losses}`)
    parts.push(`${kdRatio(kills, deaths).toFixed(2)} K/D`)
    return { label: parts.join(' · '), rows: g.rows }
  })
}

function matchHistoryCards(question, result) {
  const rows = result.rows.filter((r) => r.map !== undefined)
  if (!rows.length) return [null]
  // Tiles aggregate exactly the rows the table shows -- summing matches the table can't
  // display gave the card three contradictory scopes at once (issue #210).
  const shown = rows.slice(0, MAX_HISTORY_ROWS)
  const kills = shown.reduce((s, r) => s + (r.kills ?? 0), 0)
  const deaths = shown.reduce((s, r) => s + (r.deaths ?? 0), 0)
  // won is the asked player's own result (issue #140); null means the backend couldn't
  // resolve it -- rendered as an em dash, never guessed from blue/orange scores.
  const wins = shown.filter((r) => r.won === true).length
  const losses = shown.filter((r) => r.won === false).length
  // A single-round fragment is still a match the player played, so it counts in MATCHES, in
  // the table and in the K/D. It has no result to put in the record, so the shortfall gets a
  // tile of its own and MATCHES always equals RECORD plus NO RESULT.
  const noResult = shown.length - wins - losses
  const hasRecord = wins + losses > 0
  const summaryTiles = tilesCard(historyScopeTitle(result.history_meta, shown.length, rows.length), [
    tile('MATCHES', fmtNumber(shown.length)),
    hasRecord ? tile('RECORD', `${wins}–${losses}`) : null,
    hasRecord && noResult > 0 ? tile('NO RESULT', fmtNumber(noResult)) : null,
    tile('KILLS', fmtNumber(kills)),
    tile('DEATHS', fmtNumber(deaths)),
    tile('K/D', kdRatio(kills, deaths).toFixed(2)),
  ])
  // Only when at least one shown match has a known result -- the deterministic verdict
  // pattern, generalized beyond rate-comparison (issue #218). Never fabricated when won is
  // unresolvable for every shown match.
  if (summaryTiles && hasRecord) {
    const record = noResult > 0
      ? `Won ${wins} of ${wins + losses} with a recorded result, ${noResult} without`
      : `Won ${wins} of ${wins + losses}`
    summaryTiles.verdict = `${record}, ${kdRatio(kills, deaths).toFixed(2)} K/D.`
  }
  const cards = [summaryTiles]
  const formattedRows = shown.map((r) => [
    String(r.map ?? '—'),
    String(r.mode ?? '—'),
    r.won === true ? 'W' : r.won === false ? 'L' : '—',
    `${r.blue_score ?? '—'}–${r.orange_score ?? '—'}`,
    String(r.kills ?? '—'),
    String(r.deaths ?? '—'),
    r.shot_accuracy_pct != null ? `${r.shot_accuracy_pct}%` : '—',
  ])
  cards.push({
    kind: 'table',
    title: shown.length < rows.length
      ? `MATCHES · SHOWING ${shown.length} OF ${rows.length}`
      : 'MATCHES',
    columns: ['MAP', 'MODE', 'RESULT', 'SCORE', 'KILLS', 'DEATHS', 'ACCURACY'],
    toneColumn: 2,
    tones: shown.map((r) => (r.won === true ? 'good' : r.won === false ? 'bad' : null)),
    rowActions: shown.map(matchDrilldownQuestion),
    groups: dayGroups(shown, formattedRows),
  })
  return cards
}

const SCOREBOARD_COLUMNS = ['PLAYER', 'OPERATOR', 'K/D', 'HS%', 'ACC%', 'WEAPON']

// Beside K/D, HS% means headshots per kill to every Siege player. The stored headshot_pct is
// per shot hit instead, so it is not what this column can show. No kills is no rate at all,
// which is not the same claim as a rate of zero.
function headshotsPerKill(p) {
  if (p.headshots == null || !p.kills) return '—'
  return `${Math.round((p.headshots / p.kills) * 100)}%`
}

function scoreboardRow(p) {
  return [
    String(p.username ?? '—'),
    String(p.operator ?? '—'),
    `${p.kills ?? 0}/${p.deaths ?? 0}`,
    headshotsPerKill(p),
    p.shot_accuracy_pct != null ? `${p.shot_accuracy_pct}%` : '—',
    String(p.primary_weapon ?? '—'),
  ]
}

// rounds[] carries the whole lobby now, so the summary tiles and the K/D chart have to pick
// the asked player back out -- otherwise they'd sum all ten players and report a lobby total
// as the player's own line.
function askedPlayerRounds(d) {
  const target = String(d.username ?? '').toLowerCase()
  if (!target) return []
  const out = []
  for (const rnd of d.rounds) {
    for (const side of ['attack', 'defense']) {
      for (const row of rnd[side] ?? []) {
        if (String(row.username ?? '').toLowerCase() === target) {
          out.push({ ...row, round_number: rnd.round_number })
        }
      }
    }
  }
  return out.sort((a, b) => (a.round_number ?? 0) - (b.round_number ?? 0))
}

function matchDetailCards(question, result) {
  const d = result.match_detail
  if (!d || !Array.isArray(d.rounds) || !d.rounds.length) return [null]

  const cards = []
  const mine = askedPlayerRounds(d)

  // No username to scope by means no honest player-level summary -- show the lobby
  // scoreboard alone rather than tiles that silently total the whole team.
  if (mine.length) {
    const kills = mine.reduce((s, r) => s + (r.kills ?? 0), 0)
    const deaths = mine.reduce((s, r) => s + (r.deaths ?? 0), 0)
    const fired = mine.reduce((s, r) => s + (r.shots_fired ?? 0), 0)
    const hit = mine.reduce((s, r) => s + (r.shots_hit ?? 0), 0)
    const accuracy = fired > 0 ? Math.round((hit / fired) * 1000) / 10 : 0

    const finalScore = `${d.blue_score ?? '—'}–${d.orange_score ?? '—'}`
    const finalTile = d.won === true ? tile('FINAL', finalScore, 'good', 'W')
      : d.won === false ? tile('FINAL', finalScore, 'bad', 'L')
      : tile('FINAL', finalScore) // undeterminable (a tie, or missing team data) -- score only

    cards.push(tilesCard(`${String(d.map ?? '')} · ${String(d.mode ?? '')}`, [
      finalTile,
      tile('K/D', `${kills}/${deaths}`),
      tile('ACCURACY', `${accuracy}%`),
      tile('TIMES LAST ALIVE', d.times_last_alive != null ? fmtNumber(d.times_last_alive) : null),
      tile('PLAYED', fmtDaysAgo(d.played_at)),
      tile('DURATION', fmtDuration(d.duration_minutes)),
    ]))
  }

  cards.push({
    kind: 'match-replay-launch',
    title: 'MATCH REPLAY',
    match_id: d.match_id,
    map: d.map,
    rounds_count: d.rounds.length,
    focal_username: mine.length ? d.username : null,
  })

  // The round the backend judges most narration-worthy (clutch, else highest-kill, else
  // most recent -- see match_detail.py's _highlight_round), resolved to an array index so
  // the tabs open on it instead of always sitting on R1 (issue #217). Falls back to 0 when
  // absent or when no round in this payload actually carries that round_number.
  const activeRoundIndex = Math.max(0, d.rounds.findIndex(
    (r) => r.round_number === result.highlight_round,
  ))

  cards.push({
    kind: 'round-tabs',
    title: 'ROUNDS',
    wide: true,
    columns: SCOREBOARD_COLUMNS,
    focalUsername: mine.length ? d.username : null,
    activeRoundIndex,
    // Same three the launch card carries: a fight's Play action opens the replay viewer
    // straight from this card.
    matchId: d.match_id,
    map: d.map,
    roundsCount: d.rounds.length,
    rounds: d.rounds.map((r, i) => ({
      label: `R${(r.round_number ?? 0) + 1}`,
      // The replay endpoint is fetched by round_number, and get_match_detail drops rounds with
      // no operator-stat rows, so on a sparse match this is not the array index.
      roundNumber: r.round_number ?? i,
      // The asked player's own round result (issue #143) -- tones the round tab so the tab
      // strip doubles as a win/loss strip. null = backend couldn't resolve it, no tone.
      won: r.round_won ?? null,
      attack: (r.attack ?? []).map(scoreboardRow),
      defense: (r.defense ?? []).map(scoreboardRow),
      attackIcons: (r.attack ?? []).map((p) => operatorIconUrl(p.operator)),
      defenseIcons: (r.defense ?? []).map((p) => operatorIconUrl(p.operator)),
      // rank_points_at_match is only ever resolved from r6data's live rolling rank-history
      // window (~14 days deep, ADR-0014), which can never predate Ranked 3.0 -- always new-era.
      // Guarded on != null deliberately: rankTierAndIcon(null, ...) returns the Unranked badge
      // (correct for season-stats' "0 RP = no rank yet" semantic), but here null means "no
      // match-time data available", which must render no icon at all, not a wrong claim that
      // this player is genuinely Unranked. A real 0 (0 != null) correctly still shows the
      // Unranked badge -- that IS the "genuinely no rank" case (issue #178), not a data gap.
      attackRankIcons: (r.attack ?? []).map((p) => (
        p.rank_points_at_match != null
          ? rankTierAndIcon(p.rank_points_at_match, RANKED_3_0_SEASON_ID).iconUrl
          : null
      )),
      defenseRankIcons: (r.defense ?? []).map((p) => (
        p.rank_points_at_match != null
          ? rankTierAndIcon(p.rank_points_at_match, RANKED_3_0_SEASON_ID).iconUrl
          : null
      )),
      // Carries the accessible label the icon alone doesn't provide -- unlike the operator
      // icon (which sits beside the operator's own name), this icon sits beside the PLAYER's
      // username, so the rank tier has no adjacent text fallback. The "rank after this match"
      // qualifier mirrors ADR-0014/schema.sql's own documented caveat: this is the rank the
      // player ended up at once the match's result was applied, not the rank they carried in.
      attackRankLabels: (r.attack ?? []).map((p) => (
        p.rank_points_at_match != null
          ? `${rankTierAndIcon(p.rank_points_at_match, RANKED_3_0_SEASON_ID).text} (rank after this match)`
          : null
      )),
      defenseRankLabels: (r.defense ?? []).map((p) => (
        p.rank_points_at_match != null
          ? `${rankTierAndIcon(p.rank_points_at_match, RANKED_3_0_SEASON_ID).text} (rank after this match)`
          : null
      )),
      killFeed: (r.kill_feed ?? []).map((e) => ({
        type: e.type,
        text: e.text,
        clock: fmtClock(e.time_in_seconds),
        actorOperatorIcon: operatorIconUrl(e.actor_operator),
        actorOperatorLabel: e.actor_operator,
        ...(e.type === 'kill' ? {
          killer: e.killer,
          target: e.target,
          killerOperatorIcon: operatorIconUrl(e.killer_operator),
          killerOperatorLabel: e.killer_operator,
          causeIcon: causeIconUrl(e.kill_cause),
          // An unconfirmed cause is the killer's primary weapon standing in for a cause id
          // recparser has no name for, so the label has to say so -- the icon alone would
          // present a guess as fact. See _resolve_kill_cause in replay_ingest.py.
          causeLabel: e.kill_cause == null
            ? null
            : (e.kill_cause_confirmed ? e.kill_cause : `${e.kill_cause} (weapon not confirmed)`),
          causeConfirmed: e.kill_cause_confirmed !== false,
          targetOperatorIcon: operatorIconUrl(e.target_operator),
          targetOperatorLabel: e.target_operator,
        } : {}),
      })),
      // kill_t is elapsed seconds while the kill feed's time_in_seconds counts down, so the
      // round's origin converts it to the same clock. A round with no readable positions has
      // no origin, and then the elapsed value is all there is to show.
      engagements: (r.engagements ?? []).map((e) => {
        // Same hedge as the kill feed's causeLabel above: an unconfirmed cause is a guess,
        // not a fact, so the text has to say so.
        const causeText = e.kill_cause == null
          ? null
          : (e.kill_cause_confirmed ? e.kill_cause : `${e.kill_cause} (weapon not confirmed)`)
        return {
          id: e.id,
          killer: e.killer,
          victim: e.victim,
          clock: r.origin != null ? fmtClock(r.origin - e.kill_t) : fmtClock(e.kill_t),
          text: `${e.killer} killed ${e.victim}` + (
            e.headshot || causeText
              ? ` (${[e.headshot ? 'headshot' : null, causeText].filter(Boolean).join(', ')})`
              : ''),
          firstShooter: e.first_shooter ?? null,
          caption: e.caption ?? null,
          clip: e.clip,
        }
      }),
    })),
  })

  return cards
}

// The backend's own MIN_ENGAGEMENTS gate (5) is a hard floor for "any signal at all," not a
// "confident enough to weigh equally" bar -- a 15-fight bucket clears it easily and still
// renders visually identical to a 115-fight bucket (issue #219). This is a separate,
// stricter, display-only threshold, matching the codebase's other "confident enough"
// sample-size bar (Impact Score's MIN_ROUNDS_PLAYED = 20, issue #141).
const LOW_SAMPLE_ENGAGEMENT_THRESHOLD = 20

function rateComparisonCard(title, a, b) {
  const total = a.engagements + b.engagements
  const ra = Math.round(a.win_rate)
  const rb = Math.round(b.win_rate)
  const delta = Math.abs(ra - rb)
  const aLow = a.engagements < LOW_SAMPLE_ENGAGEMENT_THRESHOLD
  const bLow = b.engagements < LOW_SAMPLE_ENGAGEMENT_THRESHOLD
  const caveat = (aLow || bLow) ? ' Small sample on one side -- treat as provisional.' : ''
  const verdict = (delta === 0
    ? `Even split, across ${total} engagements.`
    : `${a.win_rate >= b.win_rate ? a.verdictLabel : b.verdictLabel} wins ${delta} pt${delta === 1 ? '' : 's'} more often, across ${total} engagements.`
  ) + caveat
  return {
    kind: 'rate-comparison',
    title,
    bars: [
      { label: a.label, value: a.win_rate, display: `${ra}%`, sub: `${a.engagements} fights`,
        ...(aLow ? { lowSample: true } : {}) },
      { label: b.label, value: b.win_rate, display: `${rb}%`, sub: `${b.engagements} fights`,
        ...(bLow ? { lowSample: true } : {}) },
    ],
    verdict,
  }
}

// One degree subtends 17.5 cm at 10 m; the hint rounds so the subtitle stays short.
const DEG_AT_10M_CM = 17

function sprayCards(spray) {
  if (!spray?.weapons?.length) return []
  return spray.weapons.map((w) => ({
    kind: 'spray',
    title: w.weapon,
    subtitle: `${w.shown} of ${w.bursts} bursts, ${w.avg_abs_vertical_drift_deg.toFixed(1)}° drift, `
      + `${w.avg_spread_deg.toFixed(1)}° spread, 1° is ${DEG_AT_10M_CM} cm at 10 m`,
    bursts: w.paths.map((points, i) => ({ points, kill: w.kills?.[i] === 1 })),
  }))
}

function coachingSignalCards(question, result) {
  const r = result.rows[0]
  if (!r) return [null]
  if (r.map !== undefined) {
    // Every qualifying map, not just the single worst one (issue #206, superseding the
    // unshipped part of #137/#138) -- "Kafe, 21.4%" alone gave no sense of scale. Descending,
    // matching every other bars card's convention (highest at top); the weakest map is tagged
    // 'bad' instead of sorted to the top, so charts stay visually consistent app-wide.
    //
    // Ranked on the backend's composite score, not accuracy: accuracy alone put the map this
    // player wins two thirds of at the bottom of the chart while the prose named a different
    // one. Older responses carry no score, so accuracy remains the fallback.
    const metric = (m) => (m.score === undefined || m.score === null ? m.accuracy : m.score)
    const worst = Math.min(...result.rows.map(metric))
    const rows = [...result.rows]
      .sort((a, b) => metric(b) - metric(a))
      .map((m) => ({
        label: m.map,
        value: metric(m),
        display: m.win_rate === undefined || m.win_rate === null
          ? `${m.accuracy}% (${m.rounds} rds)`
          : `${m.win_rate}% wins · ${m.accuracy}% acc`,
        ...(metric(m) === worst ? { tone: 'bad' } : {}),
      }))
    // The backend returns these weakest-first, so rows[0] is the weakest map -- the
    // deterministic verdict pattern, generalized beyond rate-comparison (issue #218).
    const weakest = result.rows[0]
    const verdict = weakest.win_rate === undefined || weakest.win_rate === null
      ? `Weakest on ${weakest.map}: ${weakest.accuracy}% accuracy across ${weakest.rounds} rounds.`
      : `Weakest on ${weakest.map}: ${weakest.win_rate}% wins and ${weakest.accuracy}% accuracy across ${weakest.matches} matches.`
    const title = result.rows.some((m) => m.score !== undefined && m.score !== null)
      ? 'MAP STRENGTH' : 'MAP ACCURACY'
    return [{ kind: 'bars', title, rows, verdict }]
  }
  if (r.side !== undefined && r.avg_vertical_drift_deg !== undefined) {
    // Recoil rows are keyed by side like accuracy_trend but carry drift in degrees, not a
    // percentage. Less drift is better; the backend computes trend on drift magnitude, so
    // improving is already the good direction. The tile shows that magnitude too: the signed
    // mean can sit near 0 while bursts rise and fall, and would contradict the arrow.
    const ARROWS = { improving: ' ↑', declining: ' ↓', stable: ' →' }
    const TONES = { improving: 'good', declining: 'bad' }
    const tiles = result.rows.map((s) => {
      const drift = s.avg_abs_vertical_drift_deg ?? s.avg_vertical_drift_deg
      return tile(
        s.side.toUpperCase(),
        drift === null || drift === undefined ? 'taps only' : `${drift}° drift${ARROWS[s.trend] ?? ''}`,
        TONES[s.trend],
      )
    })
    const coverage = r.ray_coverage_pct
    if (coverage !== null && coverage !== undefined && coverage < 80) {
      tiles.push(tile('COVERAGE', `${coverage}% of shots attributed`))
    }
    return [tilesCard('RECOIL CONTROL', tiles), ...sprayCards(result.spray)]
  }
  if (r.side !== undefined) {
    // A genuinely computed improving/declining/stable trend that previously reached only
    // the evaluation LLM prompt, never a player-visible answer of its own (issue #214).
    // trend: null (too few rounds to say) omits the arrow rather than guessing a direction.
    const ARROWS = { improving: ' ↑', declining: ' ↓', stable: ' →' }
    const TONES = { improving: 'good', declining: 'bad' }
    return [tilesCard('ACCURACY TREND', result.rows.map((s) => tile(
      s.side.toUpperCase(), `${s.accuracy}%${ARROWS[s.trend] ?? ''}`, TONES[s.trend],
    )))]
  }
  if (r.shot_first_win_rate !== undefined) {
    return [rateComparisonCard(
      'GUNFIGHT WIN RATE',
      { label: 'SHOT FIRST', verdictLabel: 'Shooting first', win_rate: r.shot_first_win_rate, engagements: r.shot_first_engagements },
      { label: "DIDN'T SHOOT FIRST", verdictLabel: 'Not shooting first', win_rate: r.not_shot_first_win_rate, engagements: r.not_shot_first_engagements },
    )]
  }
  if (r.holding_win_rate !== undefined) {
    return [rateComparisonCard(
      'POSITIONING APPROACH',
      { label: 'HELD', verdictLabel: 'Holding', win_rate: r.holding_win_rate, engagements: r.holding_engagements },
      { label: 'SWUNG', verdictLabel: 'Swinging', win_rate: r.swinging_win_rate, engagements: r.swinging_engagements },
    )]
  }
  return [null]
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
  'replay_coaching_signal': coachingSignalCards,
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
