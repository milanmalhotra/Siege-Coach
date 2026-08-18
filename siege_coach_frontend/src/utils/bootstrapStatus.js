// Pure helpers for the first-run seed restore the desktop build runs on an empty database.
// The backend's /api/bootstrap-status reports {state, table, tables_done, tables_total,
// bytes_done, bytes_total, error}; state is 'idle' (nothing to do), 'restoring', 'done' or
// 'error'. Only 'restoring' should hold the welcome form.

export function isBootstrapping(status) {
  return Boolean(status && status.state === 'restoring')
}

export function bootstrapProgressPercent(status) {
  if (!status || !status.bytes_total) return null
  const pct = (100 * (status.bytes_done || 0)) / status.bytes_total
  return Math.max(0, Math.min(100, Math.round(pct)))
}

export function bootstrapLabel(status) {
  if (!status || status.state !== 'restoring') return ''
  const done = status.tables_done || 0
  const total = status.tables_total || 0
  return total ? `Preparing example data (${done}/${total} tables)…` : 'Preparing example data…'
}
