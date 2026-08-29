import { useEffect, useMemo, useRef, useState } from 'react'
import { getReplay } from '../utils/api.js'
import FirstPersonView from './FirstPersonView.jsx'
import PlayerLegend from './PlayerLegend.jsx'
import ReplayControls from './ReplayControls.jsx'
import ReplayMapViewport from './ReplayMapViewport.jsx'
import ReplayScoreBar from './ReplayScoreBar.jsx'
import { toggleHidden } from '../utils/replayToggles.js'
import { getMapCalibration } from '../utils/mapCalibration.js'
import {
  CLIP_DEFAULT_SPEED, clampElapsed, clipBounds, fpvCandidatesFor, hitLinkLine, paddingPx,
  playFrom,
} from '../utils/replayClip.js'

export default function MatchReplayView({
  matchId, map, roundsCount, focalUsername, initialRoundNumber = 0, clip = null,
  backLabel = 'Match Summary', onBack,
}) {
  const [roundNumber, setRoundNumber] = useState(initialRoundNumber)
  const [roundsCache, setRoundsCache] = useState({})
  const [loading, setLoading] = useState(false)
  const [elapsed, setElapsed] = useState(clip ? clip.clip.start_t : 0)
  const [playing, setPlaying] = useState(false)
  const [clipMode, setClipMode] = useState(!!clip)
  const [fpvUsername, setFpvUsername] = useState(null)
  const [hiddenPlayers, setHiddenPlayers] = useState(() => new Set())
  const [prevRoundNumber, setPrevRoundNumber] = useState(roundNumber)
  const rafRef = useRef(null)
  const lastTickRef = useRef(null)

  // A clip belongs to the round it was launched from, so leaving that round leaves clip mode
  // and does not come back on returning to it.
  if (roundNumber !== prevRoundNumber) {
    setPrevRoundNumber(roundNumber)
    setElapsed(0)
    setPlaying(false)
    setClipMode(false)
    setFpvUsername(null)
  }

  const round = roundsCache[roundNumber]
  const calibration = getMapCalibration(map)
  const activeClip = clipMode && clip ? clip : null
  const clipTitle = activeClip
    ? `${activeClip.roundLabel ? `${activeClip.roundLabel} ` : ''}${activeClip.clock}, `
      + `${activeClip.killer} killed ${activeClip.victim}`
    : null
  const fpvCandidates = fpvCandidatesFor(activeClip, round?.players)
  const fpvFocal = fpvUsername
    ?? fpvCandidates.find((n) => n.toLowerCase() === focalUsername?.toLowerCase())
    ?? fpvCandidates[0]
    ?? null
  const fpvOpponent = activeClip && fpvFocal
    ? (fpvFocal.toLowerCase() === activeClip.killer?.toLowerCase()
      ? activeClip.victim
      : activeClip.killer)
    : null

  useEffect(() => {
    if (roundsCache[roundNumber] !== undefined) return
    let cancelled = false
    // This is a real network fetch (getReplay), not a value derivable during render --
    // the lint rule's "adjust state during render" pattern doesn't apply here.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setLoading(true)
    getReplay(matchId, roundNumber)
      .then((data) => {
        if (!cancelled) setRoundsCache((prev) => ({ ...prev, [roundNumber]: data }))
      })
      .catch(() => {
        if (!cancelled) {
          setRoundsCache((prev) => ({
            ...prev,
            [roundNumber]: { available: false, reason: 'Request failed' },
          }))
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => { cancelled = true }
  }, [matchId, roundNumber, roundsCache])

  useEffect(() => {
    if (!playing || !round?.available) return
    const endS = activeClip ? activeClip.clip.end_t : round.duration_s
    const speed = activeClip ? CLIP_DEFAULT_SPEED : 1
    lastTickRef.current = null
    function tick(now) {
      if (lastTickRef.current != null) {
        const deltaS = ((now - lastTickRef.current) / 1000) * speed
        setElapsed((prev) => {
          const next = prev + deltaS
          if (next >= endS) {
            setPlaying(false)
            return endS
          }
          return next
        })
      }
      lastTickRef.current = now
      rafRef.current = requestAnimationFrame(tick)
    }
    rafRef.current = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(rafRef.current)
  }, [playing, round, activeClip])

  // Recomputed only when the clip or the round data changes, not on every playback frame.
  const viewport = useMemo(() => (
    activeClip && round?.available && calibration
      ? clipBounds(round.players, activeClip, calibration, paddingPx(calibration))
      : null
  ), [activeClip, round, calibration])

  function togglePlayer(username) {
    setHiddenPlayers((prev) => toggleHidden(prev, username))
  }

  return (
    <div className="match-replay-view">
      <button type="button" className="replay-breadcrumb rajdhani" onClick={onBack}>
        &larr; {backLabel}
      </button>

      <div className="round-tab-strip rajdhani" role="tablist">
        {Array.from({ length: roundsCount }, (_, i) => i).map((i) => (
          <button
            key={i}
            type="button"
            role="tab"
            aria-selected={i === roundNumber}
            className={`round-tab ${i === roundNumber ? 'round-tab-active' : ''}`}
            onClick={() => setRoundNumber(i)}
          >
            R{i + 1}
          </button>
        ))}
      </div>

      {loading && !round && (
        <div className="replay-map-loading">
          <span className="spinner" role="status" aria-label="Loading round" />
        </div>
      )}

      {round && round.available === false && (
        <p className="replay-unavailable rajdhani">
          {round.reason === 'no positions captured for this round'
            ? 'Not available for this round'
            : 'Replay data not available for this match'}
        </p>
      )}

      {round?.available && calibration && (
        <>
          {activeClip && (
            <button
              type="button"
              className="replay-clip-back rajdhani"
              onClick={() => { setClipMode(false); setPlaying(false); setFpvUsername(null) }}
            >
              &larr; Back to round
            </button>
          )}
          {clipTitle && <p className="replay-clip-title rajdhani">{clipTitle}</p>}
          <p className="rajdhani replay-legend-hint">Toggle an operator to hide them from the replay</p>
          <PlayerLegend players={round.players} hiddenPlayers={hiddenPlayers} onToggle={togglePlayer} />
          {activeClip && (
            <ReplayScoreBar teams={round.teams} origin={round.origin} elapsed={elapsed} inline />
          )}
          <div className={activeClip && fpvFocal ? 'replay-clip-columns' : undefined}>
            <div className="replay-map-wrapper">
              {!activeClip && (
                <ReplayScoreBar teams={round.teams} origin={round.origin} elapsed={elapsed} />
              )}
              <ReplayMapViewport
                calibration={calibration}
                players={round.players}
                hiddenPlayers={hiddenPlayers}
                elapsed={elapsed}
                focalUsername={focalUsername}
                viewport={viewport}
                shotsVisible={!!activeClip}
                highlightUsernames={activeClip ? [activeClip.killer, activeClip.victim] : []}
              />
            </div>
            {activeClip && fpvFocal && (
              <div className="replay-fpv-wrapper">
                <FirstPersonView
                  players={round.players}
                  focalUsername={fpvFocal}
                  opponentUsername={fpvOpponent}
                  elapsed={elapsed}
                  hiddenPlayers={hiddenPlayers}
                  mapName={map}
                  victimUsername={
                    fpvFocal.toLowerCase() === activeClip.killer?.toLowerCase()
                      ? activeClip.victim
                      : null
                  }
                />
                {fpvCandidates.length > 1 && (
                  <button
                    type="button"
                    className="replay-fpv-swap rajdhani"
                    onClick={() => setFpvUsername(fpvOpponent)}
                  >
                    Swap view
                  </button>
                )}
              </div>
            )}
          </div>
          <ReplayControls
            elapsed={elapsed}
            durationS={activeClip ? activeClip.clip.end_t : round.duration_s}
            minS={activeClip ? activeClip.clip.start_t : 0}
            playing={playing}
            onPlayPause={() => {
              if (!playing && activeClip) setElapsed((e) => playFrom(e, activeClip.clip))
              setPlaying((p) => !p)
            }}
            onScrub={(value) => {
              setPlaying(false)
              setElapsed(activeClip ? clampElapsed(value, activeClip.clip) : value)
            }}
          />
          {activeClip?.caption && (
            <p className="replay-clip-caption rajdhani">{activeClip.caption}</p>
          )}
          {activeClip && (
            <p className="replay-clip-hit-link mono">{hitLinkLine(round.hit_link)}</p>
          )}
        </>
      )}

      <p className="replay-attribution mono">Map blueprint &copy; Ubisoft, non-commercial use</p>
    </div>
  )
}
