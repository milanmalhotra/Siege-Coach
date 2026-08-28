export default function FightsListView({ fights, onSelectFight, onBack }) {
  return (
    <div className="match-replay-view">
      <button type="button" className="replay-breadcrumb rajdhani" onClick={onBack}>
        &larr; Match Summary
      </button>

      <p className="rajdhani card-title">INVESTIGATE FIGHTS</p>

      {fights.length === 0 ? (
        <p className="round-side-empty">No fights recorded for this match</p>
      ) : (
        <ol className="feed-list mono engagement-list">
          {fights.map((fight) => (
            <li key={fight.id} className="engagement-row">
              <span className="engagement-round rajdhani">{fight.roundLabel}</span>
              <span className="engagement-clock">{fight.clock}</span>
              <span className="engagement-text">{fight.text}</span>
              {fight.firstShooter && (
                <span className="engagement-first">first shot: {fight.firstShooter}</span>
              )}
              <button
                type="button"
                className="engagement-play rajdhani"
                onClick={() => onSelectFight(fight)}
              >
                Play
              </button>
              {fight.caption && <p className="engagement-caption">{fight.caption}</p>}
            </li>
          ))}
        </ol>
      )}
    </div>
  )
}
