import { useState } from 'react'

const KILL_FEED_ICONS = { kill: '×', plant: '▲', defuse: '▼', death: '·' }

function Scoreboard({ label, columns, rows, icons }) {
  // Derived from `columns`, not hardcoded -- SCOREBOARD_COLUMNS in descriptors.js happens to
  // put OPERATOR at index 1 today, but deriving it means a future column reorder (e.g. issue
  // #179 adding a rank column) can't silently misalign the icon with the wrong cell.
  const operatorColumn = columns.indexOf('OPERATOR')

  return (
    <div className="round-side">
      <p className="rajdhani round-side-label">{label}</p>
      {rows.length === 0 ? (
        <p className="round-side-empty">Not captured in this recording</p>
      ) : (
        <table className="mono data-table">
          <thead>
            <tr>
              {columns.map((col, i) => (
                <th key={i}>{col}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((row, i) => (
              <tr key={i}>
                {row.map((cell, j) => (
                  <td key={j}>
                    {j === operatorColumn && icons?.[i] ? (
                      <span className="table-cell-icon">
                        <img className="table-icon" src={icons[i]} alt="" />
                        {cell}
                      </span>
                    ) : cell}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  )
}

export default function RoundTabs({ card }) {
  const [active, setActive] = useState(0)
  const round = card.rounds[active] ?? card.rounds[0]
  if (!round) return null

  return (
    <div className="round-tabs">
      <div className="round-tab-strip rajdhani" role="tablist">
        {card.rounds.map((r, i) => (
          <button
            key={i}
            type="button"
            role="tab"
            aria-selected={i === active}
            className={`round-tab ${i === active ? 'round-tab-active' : ''}`}
            onClick={() => setActive(i)}
          >
            {r.label}
          </button>
        ))}
      </div>

      <Scoreboard label="ATTACK" columns={card.columns} rows={round.attack} icons={round.attackIcons} />
      <Scoreboard label="DEFENSE" columns={card.columns} rows={round.defense} icons={round.defenseIcons} />

      {round.killFeed.length > 0 && (
        <div className="round-side">
          <p className="rajdhani round-side-label">KILL FEED</p>
          <ol className="feed-list mono">
            {round.killFeed.map((e, i) => (
              <li className="feed-item" key={i}>
                <span className="kill-feed-clock">{e.clock}</span>
                <span className="kill-feed-icon">{KILL_FEED_ICONS[e.type] ?? '·'}</span>
                {e.text}
              </li>
            ))}
          </ol>
        </div>
      )}
    </div>
  )
}
