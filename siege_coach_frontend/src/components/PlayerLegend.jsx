import { operatorIconUrl } from '../utils/operatorIcons.js'

function LegendGroup({ label, players, hiddenPlayers, onToggle }) {
  if (!players.length) return null
  return (
    <div className="replay-legend-group">
      <span className="rajdhani replay-legend-label">{label}</span>
      {players.map((p) => (
        <button
          key={p.username}
          type="button"
          className={`replay-legend-chip ${hiddenPlayers.has(p.username) ? 'replay-legend-chip-hidden' : ''}`}
          onClick={() => onToggle(p.username)}
        >
          {operatorIconUrl(p.operator) && (
            <img className="replay-legend-icon" src={operatorIconUrl(p.operator)} alt="" />
          )}
          {p.username}
        </button>
      ))}
    </div>
  )
}

export default function PlayerLegend({ players, hiddenPlayers, onToggle }) {
  const attack = players.filter((p) => p.side === 'attack')
  const defense = players.filter((p) => p.side === 'defense')
  const other = players.filter((p) => p.side !== 'attack' && p.side !== 'defense')
  return (
    <div className="replay-legend">
      <LegendGroup label="ATTACK" players={attack} hiddenPlayers={hiddenPlayers} onToggle={onToggle} />
      <LegendGroup label="DEFENSE" players={defense} hiddenPlayers={hiddenPlayers} onToggle={onToggle} />
      <LegendGroup label="OTHER" players={other} hiddenPlayers={hiddenPlayers} onToggle={onToggle} />
    </div>
  )
}
