export default function DataTable({ card }) {
  return (
    <table className="mono data-table">
      <thead>
        <tr>
          {card.columns.map((col, i) => (
            <th key={i}>{col}</th>
          ))}
        </tr>
      </thead>
      <tbody>
        {card.rows.map((row, i) => (
          <tr key={i} className={card.highlightRow === i ? 'row-highlight' : undefined}>
            {row.map((cell, j) => (
              <td key={j} className={card.toneColumn === j && card.tones?.[i] ? `cell-${card.tones[i]}` : undefined}>
                {card.iconColumn === j && card.icons?.[i] ? (
                  <span className="table-cell-icon">
                    <img className="table-icon" src={card.icons[i]} alt="" />
                    {cell}
                  </span>
                ) : cell}
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  )
}
