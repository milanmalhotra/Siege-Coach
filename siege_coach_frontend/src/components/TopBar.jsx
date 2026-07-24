export default function TopBar({ theme, onToggleTheme, onBrandClick }) {
  return (
    <header className="topbar">
      <button className="brand" onClick={onBrandClick} title="Back to setup" aria-label="Siege Coach — back to setup">
        <span className="brand-tick" />
        <span className="rajdhani brand-text">Siege Coach</span>
      </button>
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
