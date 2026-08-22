import { bootstrapProgressPercent, bootstrapLabel, isBootstrapError } from '../utils/bootstrapStatus.js'
import mark from '../assets/logo-mark.svg'

// The screens App.jsx shows before anything else on a desktop first run: a quiet splash while
// the bootstrap status is unknown, a progress bar while the seed restores, and an explicit
// failure state (with the backend's recorded reason) if the restore died. Rendering this
// instead of the welcome/chat views is what guarantees no question or setup call can reach a
// database that is still being loaded.
export default function FirstRunGate({ status }) {
  const failed = isBootstrapError(status)
  const pct = bootstrapProgressPercent(status)

  return (
    <div className="welcome-screen">
      <div className="welcome-card">
        <div className="wordmark">
          <div className="word-row">
            <img className="wordmark-mark" src={mark} alt="" />
            <span className="rajdhani word-plain">Siege</span>
            <span className="rajdhani word-accent">Coach</span>
          </div>
          <p className="tagline">Your personal Rainbow Six Siege analytics coach</p>
        </div>

        {failed ? (
          <div className="scanning">
            <span className="rajdhani scanning-label" role="alert">
              Preparing the local database failed. Restart Siege Coach to try again.
            </span>
            {status.error && <span className="mono scanning-count">{status.error}</span>}
          </div>
        ) : (
          <div className="scanning">
            <span className="rajdhani scanning-label" id="first-run-label" role="status">
              {bootstrapLabel(status) || 'Starting up…'}
            </span>
            <div
              className="progress-track"
              role="progressbar"
              aria-labelledby="first-run-label"
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={pct === null ? undefined : pct}
            >
              <div
                className={pct === null ? 'progress-fill indeterminate' : 'progress-fill'}
                style={pct === null ? undefined : { width: `${pct}%` }}
              />
            </div>
          </div>
        )}
      </div>
    </div>
  )
}
