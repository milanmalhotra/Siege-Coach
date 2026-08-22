import mark from '../assets/logo-mark.svg'

export default function TopBar({ theme, onToggleTheme, onBrandClick, example = false, onChangeInviteCode = null }) {
  return (
    <header className="topbar">
      <button className="brand" onClick={onBrandClick} title="Back to setup" aria-label="Siege Coach — back to setup">
        <img className="brand-mark" src={mark} alt="" />
        <span className="rajdhani brand-text">Siege Coach</span>
      </button>
      {example && (
        <span className="rajdhani example-chip" title="You are browsing bundled example data as GreasyJam">
          Example data
        </span>
      )}
      {onChangeInviteCode && (
        <button type="button" className="rajdhani invite-link" onClick={onChangeInviteCode} title="Change the invite code this app uses">
          Invite code
        </button>
      )}
      <div className="theme-toggle">
        {['dark', 'light'].map((t) => (
          <button
            key={t}
            className={`rajdhani seg ${theme === t ? 'seg-active' : ''}`}
            onClick={() => theme !== t && onToggleTheme()}
            aria-pressed={theme === t}
          >
            {t}
          </button>
        ))}
      </div>
    </header>
  )
}
