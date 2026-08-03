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

export function tierFromRankPoints(rankPoints) {
  // rank_points: 0 is real data's "no rank yet" signal, not a legitimately low rank -- the
  // ladder floor is 1,000 (issue #178).
  if (rankPoints === null || rankPoints === undefined || rankPoints === 0) return 'Unranked'
  if (rankPoints >= 4500) return 'Champions'
  const { tier, sub } = tierAndDivision(rankPoints)
  return `${tier} ${sub}`
}
