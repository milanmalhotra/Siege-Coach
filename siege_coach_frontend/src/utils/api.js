// An explicitly empty VITE_API_BASE means same-origin (the desktop build, where the backend
// serves this bundle); unset means the Vite dev server talking to uvicorn on :8000.
const BASE = import.meta.env.VITE_API_BASE ?? 'http://localhost:8000'

export class ApiError extends Error {
  constructor(status) {
    super(`Server error (${status})`)
    this.name = 'ApiError'
    this.status = status
  }
}

async function parseJsonResponse(res) {
  if (!res.ok) throw new ApiError(res.status)
  return res.json()
}

export async function postSetup(gamertag, replayDir) {
  const res = await fetch(`${BASE}/api/setup`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ gamertag, replay_dir: replayDir }),
  })
  return parseJsonResponse(res) // {ok, errors: {gamertag, replay_dir}}
}

export async function getSetupDefaults() {
  const res = await fetch(`${BASE}/api/setup-defaults`)
  return parseJsonResponse(res) // {replay_dir: string|null}
}

export async function getAppConfig() {
  const res = await fetch(`${BASE}/api/app-config`)
  return parseJsonResponse(res) // {proxy, invite_code_set, app_version}
}

export async function postInviteCode(code) {
  const res = await fetch(`${BASE}/api/invite-code`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ code }),
  })
  return parseJsonResponse(res) // {ok, label, error}
}

export async function getBootstrapStatus() {
  const res = await fetch(`${BASE}/api/bootstrap-status`)
  return parseJsonResponse(res) // {state, table, tables_done, tables_total, bytes_done, bytes_total, error, replaced}
}

export async function postReingest(replayDir) {
  const res = await fetch(`${BASE}/api/reingest`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ replay_dir: replayDir }),
  })
  return parseJsonResponse(res) // {ok, started}
}

export async function getIngestStatus() {
  const res = await fetch(`${BASE}/api/ingest-status`)
  return parseJsonResponse(res) // {state, matches_done, matches_total, rounds_ingested}
}

export async function postAsk(question, history, gamertag) {
  const res = await fetch(`${BASE}/api/ask`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ question, history, gamertag }),
  })
  return parseJsonResponse(res) // the full answer() result dict
}

export async function getReplay(matchId, roundNumber) {
  const res = await fetch(`${BASE}/api/replay/${encodeURIComponent(matchId)}/${roundNumber}`)
  return parseJsonResponse(res) // {available, duration_s, players} or {available: false, reason}
}
