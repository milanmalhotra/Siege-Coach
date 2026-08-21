import { Fragment } from 'react'

export default function DataTable({ card, onAsk }) {
  // toneColumn/tones/iconColumn/icons/highlightRow/rowActions all index by absolute row
  // position across the whole table -- unchanged whether rows are flat or grouped under day
  // headers (card.groups, issue #220), so a running counter carries the position across groups.
  let index = -1
  const renderRow = (row) => {
    index++
    const i = index
    // A row with a drilldown question becomes a button-like row: clicking it asks that
    // question, so the match detail comes back through the normal pipeline (issue #272).
    const ask = onAsk && card.rowActions?.[i] ? () => onAsk(card.rowActions[i]) : null
    const classes = [
      card.highlightRow === i ? 'row-highlight' : null,
      ask ? 'row-clickable' : null,
    ].filter(Boolean).join(' ')
    return (
      <tr
        key={i}
        className={classes || undefined}
        onClick={ask || undefined}
        onKeyDown={ask ? (e) => {
          if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); ask() }
        } : undefined}
        tabIndex={ask ? 0 : undefined}
        role={ask ? 'button' : undefined}
        title={ask ? card.rowActions[i] : undefined}
      >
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
    )
  }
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
        {card.groups
          ? card.groups.map((g, gi) => (
              <Fragment key={gi}>
                <tr className="data-table-group-header">
                  <td colSpan={card.columns.length}>{g.label}</td>
                </tr>
                {g.rows.map((row) => renderRow(row))}
              </Fragment>
            ))
          : card.rows.map((row) => renderRow(row))}
      </tbody>
    </table>
  )
}
