const BASE = 'http://localhost:8000'

export async function postSetup(gamertag, replayDir) {
  const res = await fetch(`${BASE}/api/setup`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ gamertag, replay_dir: replayDir }),
  })
  return res.json() // {ok, errors: {gamertag, replay_dir}}
}

export async function getIngestStatus() {
  const res = await fetch(`${BASE}/api/ingest-status`)
  return res.json() // {state, matches_done, matches_total, rounds_ingested}
}

export async function postAsk(question, history, gamertag) {
  const res = await fetch(`${BASE}/api/ask`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ question, history, gamertag }),
  })
  return res.json() // the full answer() result dict
}
