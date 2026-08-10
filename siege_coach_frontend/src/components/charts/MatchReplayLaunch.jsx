const SUPPORTED_MAPS = ['Border', 'Chalet']

export default function MatchReplayLaunch({ card, onOpenReplay }) {
  if (!SUPPORTED_MAPS.includes(card.map)) {
    return (
      <p className="replay-launch-unavailable rajdhani">
        Map view not available for this map yet
      </p>
    )
  }
  return (
    <button
      type="button"
      className="replay-launch-button rajdhani"
      onClick={() => onOpenReplay({
        matchId: card.match_id,
        map: card.map,
        roundsCount: card.rounds_count,
        focalUsername: card.focal_username,
      })}
    >
      View Match Replay
    </button>
  )
}
