import { useEffect, useRef, useState } from 'react'
import { postSetup, getIngestStatus, getBootstrapStatus, getSetupDefaults } from '../utils/api.js'
import { isBootstrapping, bootstrapProgressPercent, bootstrapLabel } from '../utils/bootstrapStatus.js'
import { makeExampleProfile, formDefaults } from '../utils/exampleProfile.js'
import { nextPollState } from '../utils/pollState.js'
import { scanStatusLabel, scanProgressPercent } from '../utils/scanStatus.js'

const POLL_MS = 750
const BOOTSTRAP_POLL_MS = 1000

export default function WelcomeCard({ defaults, onStarted }) {
  const initial = formDefaults(defaults)
  const [gamertag, setGamertag] = useState(initial.gamertag)
  const [replayDir, setReplayDir] = useState(initial.replayDir)
  const [errors, setErrors] = useState({ gamertag: null, replay_dir: null })
  const [phase, setPhase] = useState('idle') // 'idle' | 'submitting' | 'scanning' | 'scan_error'
  const [scan, setScan] = useState(null)
  const [startedProfile, setStartedProfile] = useState(null)
  // First-run seed restore (desktop build). null until the first poll answers; a backend that
  // has no restore running answers 'idle' or 'done' and the form is usable immediately. An
  // unreachable backend also releases the form: the submit path reports that error itself.
  const [bootstrap, setBootstrap] = useState(null)

  // Always call the latest onStarted without making it an effect dependency -- App.jsx doesn't
  // memoize the callback it passes down, so including it directly in the deps array below would
  // restart polling on any unrelated App re-render.
  const onStartedRef = useRef(onStarted)
  useEffect(() => {
    onStartedRef.current = onStarted
  })

  // Polling lives entirely in this effect, keyed on phase -- React owns the lifecycle via its
  // own cleanup, so there's no persistent ref surviving across StrictMode's dev-only
  // mount->cleanup->mount cycle to special-case: each effect run gets its own local `cancelled`
  // flag, and cleanup (phase changing away from 'scanning', or unmount) sets it. A
  // self-rescheduling setTimeout chain (poll -> await -> schedule next), not setInterval, so a
  // slow response can never overlap with the next tick and resolve out of order (which could
  // otherwise make the progress bar briefly jump backwards). The actual continue/finish/error
  // decision is nextPollState() (pollState.js) -- a pure function, unit tested independently of
  // this setTimeout/DOM orchestration.
  // Prefill the replay folder from the machine's Steam/Ubisoft install when the user has not
  // typed or stored one. Only fills an empty field, never overwrites.
  useEffect(() => {
    if (initial.replayDir) return
    let cancelled = false
    getSetupDefaults()
      .then((d) => {
        if (!cancelled && d && d.replay_dir) setReplayDir((cur) => cur || d.replay_dir)
      })
      .catch(() => {})
    return () => { cancelled = true }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  useEffect(() => {
    let cancelled = false
    let timeoutId
    async function poll() {
      let status = null
      try {
        status = await getBootstrapStatus()
      } catch {
        status = { state: 'idle' }
      }
      if (cancelled) return
      setBootstrap(status)
      if (isBootstrapping(status)) timeoutId = setTimeout(poll, BOOTSTRAP_POLL_MS)
    }
    poll()
    return () => {
      cancelled = true
      clearTimeout(timeoutId)
    }
  }, [])

  useEffect(() => {
    if (phase !== 'scanning' || !startedProfile) return

    let cancelled = false
    let timeoutId
    let failureCount = 0

    function scheduleNextPoll() {
      timeoutId = setTimeout(async () => {
        if (cancelled) return
        let decision
        try {
          const status = await getIngestStatus()
          if (cancelled) return
          setScan(status)
          decision = nextPollState(failureCount, { type: 'success', status })
        } catch {
          decision = nextPollState(failureCount, { type: 'failure' })
        }
        failureCount = decision.failureCount

        if (decision.action === 'finish') {
          onStartedRef.current(startedProfile)
          return
        }
        if (decision.action === 'error') {
          setPhase('scan_error')
          return
        }
        scheduleNextPoll()
      }, POLL_MS)
    }

    scheduleNextPoll()

    return () => {
      cancelled = true
      clearTimeout(timeoutId)
    }
  }, [phase, startedProfile])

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
      setStartedProfile({ gamertag: gamertag.trim(), replayDir: replayDir.trim() })
      setPhase('scanning')
    } catch {
      setErrors({ gamertag: null, replay_dir: 'Could not reach the Siege Coach server.' })
      setPhase('idle')
    }
  }

  // Example Data: no /api/setup call, no scan. GreasyJam's matches ship in the seed, so the
  // app is usable the moment the profile is stored.
  function handleExample() {
    if (phase !== 'idle') return
    onStartedRef.current(makeExampleProfile())
  }

  function handleCancelScan() {
    setScan(null)
    setPhase('idle')
  }

  const pct = scanProgressPercent(scan)
  const bootstrapping = isBootstrapping(bootstrap)
  const bootstrapPct = bootstrapProgressPercent(bootstrap)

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

        {phase === 'scan_error' ? (
          <div className="scanning">
            <span className="rajdhani scanning-label" role="status">
              Lost connection to the Siege Coach server. The scan may still be running.
            </span>
            <button type="button" className="rajdhani btn-secondary" onClick={handleCancelScan}>
              Back
            </button>
          </div>
        ) : phase !== 'scanning' ? (
          <>
            {bootstrapping && (
              <div className="scanning" data-testid="bootstrap">
                <span className="rajdhani scanning-label" role="status">{bootstrapLabel(bootstrap)}</span>
                <div
                  className="progress-track"
                  role="progressbar"
                  aria-valuemin={0}
                  aria-valuemax={100}
                  aria-valuenow={bootstrapPct === null ? undefined : bootstrapPct}
                >
                  <div
                    className={bootstrapPct === null ? 'progress-fill indeterminate' : 'progress-fill'}
                    style={bootstrapPct === null ? undefined : { width: `${bootstrapPct}%` }}
                  />
                </div>
              </div>
            )}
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
            <button className="rajdhani btn-start" type="submit" disabled={phase !== 'idle' || bootstrapping}>
              Start coaching
            </button>
            <button
              type="button"
              className="rajdhani btn-secondary btn-example"
              onClick={handleExample}
              disabled={phase !== 'idle' || bootstrapping}
              title="Explore Siege Coach as GreasyJam, using bundled match data"
            >
              Try it with example data
            </button>
          </>
        ) : (
          <div className="scanning">
            <span className="rajdhani scanning-label">Scanning replays…</span>
            <div
              className="progress-track"
              role="progressbar"
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={pct === null ? undefined : pct}
            >
              <div
                className={pct === null ? 'progress-fill indeterminate' : 'progress-fill'}
                style={pct === null ? undefined : { width: `${pct}%` }}
              />
            </div>
            <span className="mono scanning-count" role="status">
              {scanStatusLabel(scan)}
            </span>
            <button type="button" className="rajdhani btn-secondary" onClick={handleCancelScan}>
              Cancel
            </button>
          </div>
        )}
      </form>
    </div>
  )
}
