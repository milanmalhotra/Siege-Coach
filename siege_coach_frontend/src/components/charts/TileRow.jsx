export default function TileRow({ card }) {
  return (
    <div className="tile-row">
      {card.tiles.map((tile, i) => (
        <div className="tile" key={i}>
          <p className="tile-label">{tile.label}</p>
          {tile.badge ? (
            <div className="tile-value-row">
              <p className="rajdhani tile-value">{tile.value}</p>
              <span className="tile-badge-wrap">
                <span className={`rajdhani tile-badge ${tile.tone ? `tile-${tile.tone}` : ''}`}>
                  {tile.badge}
                </span>
              </span>
            </div>
          ) : (
            <p className={`rajdhani tile-value ${tile.tone ? `tile-${tile.tone}` : ''}`}>
              {tile.value}
            </p>
          )}
        </div>
      ))}
    </div>
  )
}
