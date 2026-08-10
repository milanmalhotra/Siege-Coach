// src/rankTiers.js
// Ranked 2.0 ladder: 100-RP divisions from Copper 5 at 1,000; Champions >= 4,500.
const TIERS = ['Copper', 'Bronze', 'Silver', 'Gold', 'Platinum', 'Emerald', 'Diamond']

// Shared by tierFromRankPoints() below and rankIcons.js's season-aware badge selection
// (issue #152) -- Ranked 3.0 only changed Champion's shape, so Copper-Diamond math is
// identical across both eras and lives in exactly one place.
export function tierAndDivision(rankPoints) {
  const division = Math.max(0, Math.floor((rankPoints - 1000) / 100))
  const tier = TIERS[Math.floor(division / 5)]
  const sub = 5 - (division % 5)
  return { tier, sub }
}

// Every tier's floor RP -- Copper 5 at 1,000 through Champions at 4,500 (issue #142).
// Ranked 2.0 and 3.0 agree on every threshold below Champions; the Ranked 3.0 change only
// reshaped Champion's internal divisions, not where it starts (see rankIcons.js).
const TIER_THRESHOLDS = [...TIERS.map((tier, i) => ({ label: tier, value: 1000 + i * 500 })),
  { label: 'Champions', value: 4500 }]

// The tier-threshold crossings a plotted RP range [min, max] actually spans, for the
// season-trend line's markLines -- raw RP alone doesn't tell a player "I crossed into
// Platinum." Inclusive of a threshold sitting exactly at either edge.
export function tierThresholdsInRange(min, max) {
  if (min == null || max == null || min === max) return []
  const lo = Math.min(min, max)
  const hi = Math.max(min, max)
  return TIER_THRESHOLDS
    .filter((t) => t.value >= lo && t.value <= hi)
    .map((t) => ({ label: t.label.toUpperCase(), value: t.value }))
}

// Progress toward the next tier (issue #216): "how far off is Diamond?" is unanswerable from
// a bare RP number even though every threshold needed to compute it already ships to the
// browser. Returns null for Unranked (0/null/undefined) and for Champions, the ladder's
// ceiling -- there is no "next tier" to progress toward at or above 4,500.
export function progressToNextTier(rankPoints) {
  if (rankPoints === null || rankPoints === undefined || rankPoints === 0) return null
  if (rankPoints >= 4500) return null
  let currentIdx = 0
  for (let i = 0; i < TIER_THRESHOLDS.length; i++) {
    if (rankPoints >= TIER_THRESHOLDS[i].value) currentIdx = i
  }
  const current = TIER_THRESHOLDS[currentIdx]
  const next = TIER_THRESHOLDS[currentIdx + 1]
  const span = next.value - current.value
  const pct = Math.min(100, Math.max(0, Math.round(((rankPoints - current.value) / span) * 100)))
  return {
    nextLabel: next.label.toUpperCase(),
    rpToNext: Math.max(0, next.value - rankPoints),
    progressPct: pct,
  }
}

export function tierFromRankPoints(rankPoints) {
  // rank_points: 0 is real data's "no rank yet" signal, not a legitimately low rank -- the
  // ladder floor is 1,000 (issue #178).
  if (rankPoints === null || rankPoints === undefined || rankPoints === 0) return 'Unranked'
  if (rankPoints >= 4500) return 'Champions'
  const { tier, sub } = tierAndDivision(rankPoints)
  return `${tier} ${sub}`
}
