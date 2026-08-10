export default function ComparePanel({ card }) {
  return (
    <div className="compare-panel">
      {card.metrics.map((m, i) => {
        const max = Math.max(...m.values)
        return (
          <div className="compare-metric" key={i}>
            <p className="rajdhani compare-metric-label">{m.label}</p>
            {card.players.map((player, side) => (
              <div
                className={`compare-row ${m.leader === side ? 'compare-leader' : ''}`}
                key={side}
              >
                <span className="mono compare-player">{player}</span>
                <div className="rate-bar-track">
                  <div
                    className={`rate-bar-fill rate-bar-fill-${side === 0 ? 'a' : 'b'}`}
                    style={{ width: `${max > 0 ? (m.values[side] / max) * 100 : 0}%` }}
                  />
                </div>
                <span className="rajdhani compare-value">{m.displays[side]}</span>
              </div>
            ))}
          </div>
        )
      })}
    </div>
  )
}
