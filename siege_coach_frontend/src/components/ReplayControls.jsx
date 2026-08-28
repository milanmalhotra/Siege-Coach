function fmtSeconds(s) {
  const m = Math.floor(s / 60)
  const sec = Math.floor(s % 60)
  return `${m}:${String(sec).padStart(2, '0')}`
}

export default function ReplayControls({ elapsed, durationS, minS, playing, onPlayPause, onScrub }) {
  return (
    <div className="replay-controls">
      <button type="button" className="replay-play-button rajdhani" onClick={onPlayPause}>
        {playing ? 'Pause' : 'Play'}
      </button>
      <input
        type="range"
        className="replay-scrub"
        min={minS ?? 0}
        max={durationS}
        step={0.1}
        value={elapsed}
        onChange={(e) => onScrub(Number(e.target.value))}
      />
      <span className="mono replay-clock">{fmtSeconds(elapsed)} / {fmtSeconds(durationS)}</span>
    </div>
  )
}
