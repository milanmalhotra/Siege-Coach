export default function TileRow({ card }) {
  return (
    <div className="tile-row">
      {card.tiles.map((tile, i) => (
        <div className="tile" key={i}>
          <p className="tile-label">{tile.label}</p>
          <p className={`rajdhani tile-value ${tile.tone ? `tile-${tile.tone}` : ''}`}>
            {tile.value}
          </p>
        </div>
      ))}
    </div>
  )
}
