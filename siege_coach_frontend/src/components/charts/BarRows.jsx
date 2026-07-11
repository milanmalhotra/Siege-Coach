export default function BarRows({ card }) {
  const max = card.rows[0]?.value || 1
  return (
    <div className="bar-rows">
      {card.rows.map((row, i) => {
        const first = i === 0
        const width = Math.max(0, Math.min(100, (row.value / max) * 100))
        return (
          <div className="bar-row" key={i}>
            <p className="rajdhani bar-label">{row.label}</p>
            <div className="bar-track">
              <div
                className={`bar-fill ${first ? 'bar-fill-primary' : 'bar-fill-secondary'}`}
                style={{ width: `${width}%` }}
              />
            </div>
            <p className={`mono bar-value ${first ? 'bar-value-primary' : ''}`}>
              {row.display}
            </p>
          </div>
        )
      })}
    </div>
  )
}
