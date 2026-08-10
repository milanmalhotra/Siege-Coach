// card.verdict is rendered generically by VizPanel below every card kind, not here
// (issue #218 -- the verdict-line pattern generalized beyond this card).
export default function RateComparison({ card }) {
  return (
    <div className="rate-comparison">
      {card.bars.map((bar, i) => (
        <div className="rate-bar-row" key={i}>
          <div className="rate-bar-header">
            <span className="rate-bar-label">
              {bar.label}
              {bar.lowSample && <span className="card-badge card-badge-warn">LOW SAMPLE</span>}
            </span>
            <span className="rajdhani rate-bar-display">{bar.display}</span>
          </div>
          <div className="rate-bar-track">
            <div
              className={`rate-bar-fill rate-bar-fill-${i === 0 ? 'a' : 'b'} ${bar.lowSample ? 'rate-bar-fill-low-sample' : ''}`}
              style={{ width: `${bar.value}%` }}
            />
          </div>
          {bar.sub && <p className="rate-bar-sub">{bar.sub}</p>}
        </div>
      ))}
    </div>
  )
}
