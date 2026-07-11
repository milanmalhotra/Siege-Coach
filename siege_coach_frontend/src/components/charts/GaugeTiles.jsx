export default function GaugeTiles({ card }) {
  return (
    <div className="gauge-grid">
      {card.tiles.map((tile, i) => {
        const value = Math.round(tile.value)
        return (
          <div className="gauge-tile" key={i}>
            <p className="gauge-label">{tile.label}</p>
            <p className="rajdhani gauge-value">{value}</p>
            <div className="gauge-track">
              <div className="gauge-fill" style={{ width: `${value}%` }} />
            </div>
          </div>
        )
      })}
    </div>
  )
}
