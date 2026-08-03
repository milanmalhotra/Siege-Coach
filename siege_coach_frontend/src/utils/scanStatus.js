// Pure label/progress logic for WelcomeCard's ingest-status display -- mirrors pollState.js's
// convention of keeping the poll/render state machine testable independent of React.
export function scanStatusLabel(scan) {
  if (!scan) return 'Starting…'
  if (scan.phase === 'enriching') return 'Resolving player ranks…'
  return `${scan.rounds_ingested} rounds ingested · match ${scan.matches_done} of ${scan.matches_total}`
}

export function scanProgressPercent(scan) {
  if (!scan || scan.phase === 'enriching' || !(scan.matches_total > 0)) return null
  return Math.round((scan.matches_done / scan.matches_total) * 100)
}
