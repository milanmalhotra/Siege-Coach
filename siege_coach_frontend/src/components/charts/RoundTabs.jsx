import { useState } from 'react'
import KillLine from '../KillLine.jsx'

const KILL_FEED_ICONS = { kill: '×', plant: '▲', defuse: '▼', death: '·' }

// Keyed by column name (not position) for the same reason IconCell below matches by name --
// content-dependent auto-layout was the bug (attack/defense tables and different rounds each
// sized columns off their own longest cell, so nothing lined up); these are the fix.
const COLUMN_WIDTHS = {
  PLAYER: '26%',
  OPERATOR: '22%',
  'K/D': '12%',
  'HS%': '12%',
  'ACC%': '12%',
  WEAPON: '16%',
}

function IconCell({ src, label, children }) {
  if (!src) return children
  return (
    <span className="table-cell-icon">
      <img className="table-icon" src={src} alt={label ?? ''} title={label} />
      {children}
    </span>
  )
}

function KillFeedEntry({ e }) {
  if (e.type !== 'kill' || !e.killer || !e.target) {
    return (
      <li className="feed-item">
        <span className="kill-feed-clock">{e.clock}</span>
        <span className="kill-line">
          {e.actorOperatorIcon
            ? <img className="kill-line-op-icon" src={e.actorOperatorIcon}
                   alt={e.actorOperatorLabel ?? ''} title={e.actorOperatorLabel} />
            : <span className="kill-feed-icon">{KILL_FEED_ICONS[e.type] ?? '·'}</span>}
          <span>{e.text}</span>
        </span>
      </li>
    )
  }
  return (
    <li className="feed-item" aria-label={e.text}>
      <span className="kill-feed-clock">{e.clock}</span>
      <KillLine
        killer={e.killer} target={e.target}
        killerOperatorIcon={e.killerOperatorIcon} killerOperatorLabel={e.killerOperatorLabel}
        weaponIcon={e.weaponIcon} weaponLabel={e.weaponLabel} weaponIconColor="var(--accent)"
        targetOperatorIcon={e.targetOperatorIcon} targetOperatorLabel={e.targetOperatorLabel}
      />
    </li>
  )
}

function Scoreboard({ label, columns, rows, icons, rankIcons, rankLabels }) {
  // Columns are matched by name (columns.indexOf(...)), not a hardcoded position -- a future
  // reorder of SCOREBOARD_COLUMNS in descriptors.js must not silently misalign an icon with the
  // wrong cell. OPERATOR carries the operator icon (decorative -- the operator name is the
  // adjacent text). PLAYER carries the rank-at-match icon (NOT decorative -- unlike the
  // operator case, the adjacent text is the username, not the rank, so IconCell's alt/title
  // is the only place the rank tier is exposed to a screen reader or a hover).
  const operatorColumn = columns.indexOf('OPERATOR')
  const playerColumn = columns.indexOf('PLAYER')

  return (
    <div className="round-side">
      <p className="rajdhani round-side-label">{label}</p>
      {rows.length === 0 ? (
        <p className="round-side-empty">Not captured in this recording</p>
      ) : (
        <table className="mono data-table scoreboard-table">
          <colgroup>
            {columns.map((col, i) => (
              <col key={i} style={{ width: COLUMN_WIDTHS[col] }} />
            ))}
          </colgroup>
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
                    {j === operatorColumn ? (
                      <IconCell src={icons?.[i]} label={null}>{cell}</IconCell>
                    ) : j === playerColumn ? (
                      <IconCell src={rankIcons?.[i]} label={rankLabels?.[i]}>{cell}</IconCell>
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
            aria-label={r.won === true ? `${r.label} — round won`
              : r.won === false ? `${r.label} — round lost` : r.label}
            className={`round-tab ${i === active ? 'round-tab-active' : ''} ${
              r.won === true ? 'round-tab-won' : r.won === false ? 'round-tab-lost' : ''}`}
            onClick={() => setActive(i)}
          >
            {r.label}
          </button>
        ))}
      </div>

      <Scoreboard label="ATTACK" columns={card.columns} rows={round.attack}
                  icons={round.attackIcons} rankIcons={round.attackRankIcons}
                  rankLabels={round.attackRankLabels} />
      <Scoreboard label="DEFENSE" columns={card.columns} rows={round.defense}
                  icons={round.defenseIcons} rankIcons={round.defenseRankIcons}
                  rankLabels={round.defenseRankLabels} />

      {round.killFeed.length > 0 && (
        <div className="round-side">
          <p className="rajdhani round-side-label">KILL FEED</p>
          <ol className="feed-list mono">
            {round.killFeed.map((e, i) => (
              <KillFeedEntry e={e} key={i} />
            ))}
          </ol>
        </div>
      )}
    </div>
  )
}
