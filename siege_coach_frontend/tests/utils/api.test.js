import { describe, it, expect, vi, afterEach } from 'vitest'
import { getReplay, postReingest } from '../../src/utils/api.js'

describe('getReplay', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('fetches the per-round replay endpoint and returns the parsed JSON', async () => {
    const fakeResponse = { available: true, duration_s: 90, players: [] }
    global.fetch = vi.fn().mockResolvedValue({
      ok: true,
      json: () => Promise.resolve(fakeResponse),
    })

    const result = await getReplay('abc123', 2)

    expect(global.fetch).toHaveBeenCalledWith('http://localhost:8000/api/replay/abc123/2')
    expect(result).toEqual(fakeResponse)
  })
})

describe('postReingest', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('posts the replay folder and returns whether ingestion started', async () => {
    global.fetch = vi.fn().mockResolvedValue({
      ok: true,
      json: () => Promise.resolve({ ok: true, started: true }),
    })

    const result = await postReingest('C:/replays')

    expect(global.fetch).toHaveBeenCalledWith('http://localhost:8000/api/reingest', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ replay_dir: 'C:/replays' }),
    })
    expect(result).toEqual({ ok: true, started: true })
  })
})
