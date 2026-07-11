import { useEffect, useRef, useState } from 'react'
import { postSetup, getIngestStatus } from '../api.js'

const POLL_MS = 750

export default function WelcomeCard({ defaults, onStarted }) {
  const [gamertag, setGamertag] = useState(defaults?.gamertag ?? '')
  const [replayDir, setReplayDir] = useState(defaults?.replayDir ?? '')
  const [errors, setErrors] = useState({ gamertag: null, replay_dir: null })
  const [phase, setPhase] = useState('idle') // 'idle' | 'submitting' | 'scanning'
  const [scan, setScan] = useState(null)
  const pollRef = useRef(null)
  const finishedRef = useRef(false)

  useEffect(() => {
    // Reset on (re)mount: StrictMode's dev-only mount→cleanup→mount cycle runs the
    // cleanup below on the SAME fiber (refs persist), which would otherwise leave
    // finishedRef permanently true and make every poll tick bail forever.
    finishedRef.current = false
    return () => {
      finishedRef.current = true
      clearInterval(pollRef.current)
    }
  }, [])

  async function handleSubmit(e) {
    e.preventDefault()
    if (phase !== 'idle') return
    setPhase('submitting')
    try {
      const result = await postSetup(gamertag.trim(), replayDir.trim())
      if (!result.ok) {
        setErrors(result.errors)
        setPhase('idle')
        return
      }
      setErrors({ gamertag: null, replay_dir: null })
      setPhase('scanning')
      pollRef.current = setInterval(async () => {
        try {
          const status = await getIngestStatus()
          if (finishedRef.current) return
          setScan(status)
          if (status.state === 'done' || status.state === 'error') {
            finishedRef.current = true
            clearInterval(pollRef.current)
            onStarted({ gamertag: gamertag.trim(), replayDir: replayDir.trim() })
          }
        } catch {
          return
        }
      }, POLL_MS)
    } catch {
      setErrors({ gamertag: null, replay_dir: 'Could not reach the Siege Coach server.' })
      setPhase('idle')
    }
  }

  const pct = scan && scan.matches_total > 0
    ? Math.round((scan.matches_done / scan.matches_total) * 100)
    : null

  return (
    <div className="welcome-screen">
      <form className="welcome-card" onSubmit={handleSubmit}>
        <div className="wordmark">
          <div className="word-row">
            <span className="tick" />
            <span className="rajdhani word-accent">Siege</span>
            <span className="rajdhani word-plain">Coach</span>
          </div>
          <p className="tagline">Your personal Rainbow Six Siege analytics coach</p>
        </div>

        {phase !== 'scanning' ? (
          <>
            <label className="input-group">
              <span className="rajdhani field-label">Gamertag</span>
              <input
                className={errors.gamertag ? 'field field-error' : 'field'}
                value={gamertag}
                onChange={(e) => setGamertag(e.target.value)}
                placeholder="e.g. greasyjam"
              />
              {errors.gamertag && <span className="error-text">{errors.gamertag}</span>}
            </label>
            <label className="input-group">
              <span className="rajdhani field-label">Replay folder</span>
              <input
                className={errors.replay_dir ? 'field mono field-error' : 'field mono'}
                value={replayDir}
                onChange={(e) => setReplayDir(e.target.value)}
                placeholder="C:\Users\you\Documents\R6\replays"
              />
              {errors.replay_dir && <span className="error-text">{errors.replay_dir}</span>}
            </label>
            <button className="rajdhani btn-start" type="submit" disabled={phase !== 'idle'}>
              Start coaching
            </button>
          </>
        ) : (
          <div className="scanning">
            <span className="rajdhani scanning-label">Scanning replays…</span>
            <div className="progress-track">
              <div
                className={pct === null ? 'progress-fill indeterminate' : 'progress-fill'}
                style={pct === null ? undefined : { width: `${pct}%` }}
              />
            </div>
            <span className="mono scanning-count">
              {scan
                ? `${scan.rounds_ingested} rounds ingested · match ${scan.matches_done} of ${scan.matches_total}`
                : 'Starting…'}
            </span>
          </div>
        )}
      </form>
    </div>
  )
}
