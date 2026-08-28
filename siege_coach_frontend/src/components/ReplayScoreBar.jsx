function fmtGameClock(s) {
  const clamped = Math.max(0, s)
  const m = Math.floor(clamped / 60)
  const sec = Math.floor(clamped % 60)
  return `${m}:${String(sec).padStart(2, '0')}`
}

export default function ReplayScoreBar({
  teams, origin, elapsed, inline = false,
}) {
  if (!teams?.your_team || !teams?.enemy_team) return null
  return (
    <div className={inline ? 'replay-score-bar replay-score-bar-inline' : 'replay-score-bar'}>
      <div className={`replay-score-team replay-score-team-${teams.your_team.role}`}>
        <span className="rajdhani replay-score-team-label">Your Team</span>
        <span className="mono replay-score-value">{teams.your_team.score}</span>
      </div>
      <span className="mono replay-score-clock">{fmtGameClock(origin - elapsed)}</span>
      <div className={`replay-score-team replay-score-team-${teams.enemy_team.role}`}>
        <span className="mono replay-score-value">{teams.enemy_team.score}</span>
        <span className="rajdhani replay-score-team-label">Enemy Team</span>
      </div>
    </div>
  )
}
