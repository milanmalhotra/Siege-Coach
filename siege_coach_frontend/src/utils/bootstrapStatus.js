// Pure helpers for the first-run seed restore the desktop build runs on an empty database.
// The backend's /api/bootstrap-status reports {state, table, tables_done, tables_total,
// bytes_done, bytes_total, error, replaced}; state is 'idle' (nothing to do), 'restoring',
// 'done' or 'error'. Only 'restoring' should hold the welcome form.
import { isExampleProfile } from './exampleProfile.js'

export function isBootstrapping(status) {
  return Boolean(status && status.state === 'restoring')
}

export function isBootstrapError(status) {
  return Boolean(status && status.state === 'error')
}

export const MAX_BOOTSTRAP_POLL_FAILURES = 5

// Pure decision step for App's first-run poll, mirroring pollState.js's nextPollState:
// keep polling while restoring, settle on idle/done/error (the caller renders error itself),
// and only give up on the backend after MAX consecutive fetch failures ('unreachable', which
// the caller treats as "no restore to wait for" -- the ask/setup paths report unreachability
// with their own messages).
export function nextBootstrapPoll(prevFailureCount, outcome) {
  if (outcome.type === 'success') {
    if (outcome.status.state === 'restoring') return { action: 'continue', failureCount: 0 }
    return { action: 'settled', failureCount: 0 }
  }
  const failureCount = prevFailureCount + 1
  if (failureCount >= MAX_BOOTSTRAP_POLL_FAILURES) {
    return { action: 'unreachable', failureCount }
  }
  return { action: 'continue', failureCount }
}

export function bootstrapProgressPercent(status) {
  if (!status || !status.bytes_total) return null
  const pct = (100 * (status.bytes_done || 0)) / status.bytes_total
  return Math.max(0, Math.min(100, Math.round(pct)))
}

export function bootstrapLabel(status) {
  if (!status || status.state !== 'restoring') return ''
  // The load finishes at 28/28 and then checks every row count and foreign key before it
  // commits, which is seconds of a bar sitting full. Say so rather than looking hung.
  if (status.phase === 'verifying') return 'Checking example data…'
  const done = status.tables_done || 0
  const total = status.tables_total || 0
  return total ? `Preparing example data (${done}/${total} tables)…` : 'Preparing example data…'
}

// A restore that replaced existing data has TRUNCATEd the replay tables, so whatever the
// tester had ingested is gone. The .rec files on disk are the source of truth and ingestion is
// idempotent, so the app just runs it again. Example Data has no folder to re-read -- its
// matches ARE the seed, which the restore has just put back.
export function shouldReingestAfterRestore(status, profile) {
  if (!status || status.state !== 'done' || !status.replaced) return false
  if (!profile || isExampleProfile(profile)) return false
  return Boolean(profile.replayDir)
}
