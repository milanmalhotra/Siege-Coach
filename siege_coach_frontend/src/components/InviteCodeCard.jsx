import { useState } from 'react'
import { postInviteCode } from '../utils/api.js'
import mark from '../assets/logo-mark.svg'

// First-run screen for the desktop build: one field, verified against the hosted proxy by the
// backend (/api/invite-code) and stored on this machine. Also reachable later from the top bar
// to change the code. onDone() is called after a successful save; onCancel is only offered
// when a code already exists (changing, not first run).
export default function InviteCodeCard({ onDone, onCancel }) {
  const [code, setCode] = useState('')
  const [error, setError] = useState(null)
  const [busy, setBusy] = useState(false)

  async function handleSubmit(e) {
    e.preventDefault()
    if (busy) return
    setBusy(true)
    setError(null)
    try {
      const result = await postInviteCode(code.trim())
      if (!result.ok) {
        setError(result.error || 'That code did not work.')
        return
      }
      onDone(result)
    } catch {
      setError('Could not reach the Siege Coach app. Try again in a moment.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="welcome-screen">
      <form className="welcome-card" onSubmit={handleSubmit}>
        <div className="wordmark">
          <div className="word-row">
            <img className="wordmark-mark" src={mark} alt="" />
            <span className="rajdhani word-plain">Siege</span>
            <span className="rajdhani word-accent">Coach</span>
          </div>
          <p className="tagline">Enter your invite code to get started</p>
        </div>
        <label className="input-group">
          <span className="rajdhani field-label">Invite code</span>
          <input
            className={error ? 'field mono field-error' : 'field mono'}
            value={code}
            onChange={(e) => setCode(e.target.value)}
            placeholder="xxxx-xxxx-xxxx"
            autoFocus
            spellCheck={false}
          />
          {error && <span className="error-text">{error}</span>}
        </label>
        <button className="rajdhani btn-start" type="submit" disabled={busy || !code.trim()}>
          {busy ? 'Checking…' : 'Continue'}
        </button>
        {onCancel && (
          <button type="button" className="rajdhani btn-secondary btn-example" onClick={onCancel} disabled={busy}>
            Cancel
          </button>
        )}
      </form>
    </div>
  )
}
