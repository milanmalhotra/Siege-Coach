import { useState } from 'react'
import KillLine from '../KillLine.jsx'

const KILL_FEED_ICONS = { kill: '×', plant: '▲', disable: '▼', death: '·' }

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
        causeIcon={e.causeIcon} causeLabel={e.causeLabel} causeIconColor="var(--accent)"
        causeConfirmed={e.causeConfirmed}
        targetOperatorIcon={e.targetOperatorIcon} targetOperatorLabel={e.targetOperatorLabel}
      />
    </li>
  )
}

function Scoreboard({ label, columns, rows, icons, rankIcons, rankLabels, focalUsername }) {
  // Columns are matched by name (columns.indexOf(...)), not a hardcoded position -- a future
  // reorder of SCOREBOARD_COLUMNS in descriptors.js must not silently misalign an icon with the
  // wrong cell. OPERATOR carries the operator icon (decorative -- the operator name is the
  // adjacent text). PLAYER carries the rank-at-match icon (NOT decorative -- unlike the
  // operator case, the adjacent text is the username, not the rank, so IconCell's alt/title
  // is the only place the rank tier is exposed to a screen reader or a hover).
  const operatorColumn = columns.indexOf('OPERATOR')
  const playerColumn = columns.indexOf('PLAYER')
  // Row match is case-insensitive and by PLAYER-column text, not a separate username field
  // -- rows are already plain cell arrays by the time they reach here (issue #217).
  const focal = focalUsername ? String(focalUsername).toLowerCase() : null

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
              <tr
                key={i}
                className={playerColumn >= 0 && focal
                  && String(row[playerColumn]).toLowerCase() === focal ? 'row-highlight' : undefined}
              >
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

export default function RoundTabs({ card, onOpenReplay }) {
  const [active, setActive] = useState(card.activeRoundIndex ?? 0)
  // Same render-phase reset pattern as VizPanel's prevSpec check -- a new match-detail
  // answer reuses this component instance (same position in the card list), so a plain
  // useState initializer alone would only apply activeRoundIndex on first mount, not when
  // the user asks about a different match (issue #217).
  const [prevCard, setPrevCard] = useState(card)
  if (card !== prevCard) {
    setPrevCard(card)
    setActive(card.activeRoundIndex ?? 0)
  }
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
                  rankLabels={round.attackRankLabels} focalUsername={card.focalUsername} />
      <Scoreboard label="DEFENSE" columns={card.columns} rows={round.defense}
                  icons={round.defenseIcons} rankIcons={round.defenseRankIcons}
                  rankLabels={round.defenseRankLabels} focalUsername={card.focalUsername} />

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

      {round.engagements?.length > 0 && (
        <div className="round-side">
          <p className="rajdhani round-side-label">FIGHTS</p>
          <ol className="feed-list mono engagement-list">
            {round.engagements.map((e) => (
              <li key={e.id} className="engagement-row">
                <span className="engagement-clock">{e.clock}</span>
                <span className="engagement-text">{e.text}</span>
                {e.firstShooter && <span className="engagement-first">first shot: {e.firstShooter}</span>}
                <button
                  type="button"
                  className="engagement-play rajdhani"
                  onClick={() => onOpenReplay({
                    matchId: card.matchId,
                    map: card.map,
                    roundsCount: card.roundsCount,
                    focalUsername: card.focalUsername,
                    roundNumber: round.roundNumber ?? active,
                    clip: e,
                  })}
                >
                  Play
                </button>
                {e.caption && <p className="engagement-caption">{e.caption}</p>}
              </li>
            ))}
          </ol>
        </div>
      )}
    </div>
  )
}
