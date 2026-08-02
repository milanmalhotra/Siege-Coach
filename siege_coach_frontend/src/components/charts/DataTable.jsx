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
          <tr key={i}>
            {row.map((cell, j) => (
              <td key={j}>
                {card.iconColumn === j && card.icons?.[i] && (
                  <img className="table-icon" src={card.icons[i]} alt="" />
                )}
                {cell}
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  )
}
