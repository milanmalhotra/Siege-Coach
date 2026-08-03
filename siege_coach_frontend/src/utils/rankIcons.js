// src/rankIcons.js
import { tierAndDivision, tierFromRankPoints } from './rankTiers.js'
import { preloadImages } from './preloadImages.js'

// Y11S2 "System Override" -- verified against the local `seasons` table (chronological
// 0-indexed season_id, per _season_chronological_lookup() in the backend's live_stats.py).
// Ranked 3.0 launched this season; ranked_icons_new is the correct badge set from here on,
// ranked_icons_old for anything before it (issue #152).
export const RANKED_3_0_SEASON_ID = 42

function globToBasenameMap(glob) {
  const map = {}
  for (const [path, url] of Object.entries(glob)) {
    map[path.split('/').pop().replace(/\.png$/, '')] = url
  }
  return map
}

const OLD = globToBasenameMap(
  import.meta.glob('../../resources/ranked_icons_old/*.png', { eager: true, query: '?url', import: 'default' }),
)
const NEW = globToBasenameMap(
  import.meta.glob('../../resources/ranked_icons_new/*.png', { eager: true, query: '?url', import: 'default' }),
)

preloadImages([...Object.values(OLD), ...Object.values(NEW)])

// Champion divisions researched against real player profiles on r6.tracker.network. 4900+ RP
// is real players' global leaderboard placement in-game, which this app has no data source
// for -- capped at division 1 rather than inventing a fake placement number (issue #152).
//
// These thresholds are NOT corroborated by `r6 encyclopedia/ranks.csv`, which lists Champion
// as a single flat band (no sub-divisions) and may simply predate Ranked 3.0's Champion split.
// If a future season shifts these numbers, this function is the one to revisit.
function championBand(rankPoints) {
  if (rankPoints >= 4900) return 1
  if (rankPoints >= 4800) return 2
  if (rankPoints >= 4700) return 3
  if (rankPoints >= 4600) return 4
  return 5
}

// Returns { text, iconUrl }. iconUrl is null on any lookup miss -- callers render
// text-only, never a broken image.
export function rankTierAndIcon(rankPoints, seasonId) {
  // rank_points: 0 is real data's "no rank yet" signal, not a legitimately low rank -- the
  // ladder floor is 1,000 (issue #178).
  if (rankPoints === null || rankPoints === undefined || rankPoints === 0) {
    return { text: 'Unranked', iconUrl: OLD.unranked ?? null }
  }
  const isNewEra = seasonId != null && seasonId >= RANKED_3_0_SEASON_ID
  const set = isNewEra ? NEW : OLD
  if (rankPoints >= 4500) {
    if (!isNewEra) return { text: 'Champions', iconUrl: set.champion ?? null }
    const band = championBand(rankPoints)
    return { text: `Champions ${band}`, iconUrl: set[`champion-${band}`] ?? null }
  }
  const { tier, sub } = tierAndDivision(rankPoints)
  return { text: tierFromRankPoints(rankPoints), iconUrl: set[`${tier.toLowerCase()}-${sub}`] ?? null }
}
