import { useEffect, useRef, useState } from 'react'
import { getReplay } from '../utils/api.js'
import PlayerLegend from './PlayerLegend.jsx'
import ReplayControls from './ReplayControls.jsx'
import ReplayMapViewport from './ReplayMapViewport.jsx'
import ReplayCalibrationPanel from './ReplayCalibrationPanel.jsx'
import { toggleHidden } from '../utils/replayToggles.js'
import { getMapCalibration } from '../utils/mapCalibration.js'

export default function MatchReplayView({ matchId, map, roundsCount, focalUsername, onBack }) {
  const [roundNumber, setRoundNumber] = useState(0)
  const [roundsCache, setRoundsCache] = useState({})
  const [loading, setLoading] = useState(false)
  const [elapsed, setElapsed] = useState(0)
  const [playing, setPlaying] = useState(false)
  const [hiddenPlayers, setHiddenPlayers] = useState(() => new Set())
  const [prevRoundNumber, setPrevRoundNumber] = useState(roundNumber)
  const [showCalibration, setShowCalibration] = useState(false)
  const [calibrationOverride, setCalibrationOverride] = useState(() => getMapCalibration(map))
  const [prevMap, setPrevMap] = useState(map)
  const rafRef = useRef(null)
  const lastTickRef = useRef(null)

  if (roundNumber !== prevRoundNumber) {
    setPrevRoundNumber(roundNumber)
    setElapsed(0)
    setPlaying(false)
  }

  if (map !== prevMap) {
    setPrevMap(map)
    setCalibrationOverride(getMapCalibration(map))
  }

  const round = roundsCache[roundNumber]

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
    lastTickRef.current = null
    function tick(now) {
      if (lastTickRef.current != null) {
        const deltaS = (now - lastTickRef.current) / 1000
        setElapsed((prev) => {
          const next = prev + deltaS
          if (next >= round.duration_s) {
            setPlaying(false)
            return round.duration_s
          }
          return next
        })
      }
      lastTickRef.current = now
      rafRef.current = requestAnimationFrame(tick)
    }
    rafRef.current = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(rafRef.current)
  }, [playing, round])

  function togglePlayer(username) {
    setHiddenPlayers((prev) => toggleHidden(prev, username))
  }

  return (
    <div className="match-replay-view">
      <button type="button" className="replay-breadcrumb rajdhani" onClick={onBack}>
        &larr; Match Summary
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

      {loading && !round && <p className="replay-loading rajdhani">Loading round...</p>}

      {round && round.available === false && (
        <p className="replay-unavailable rajdhani">
          {round.reason === 'no positions captured for this round'
            ? 'Not available for this round'
            : 'Replay data not available for this match'}
        </p>
      )}

      {round?.available && calibrationOverride && (
        <>
          <div className="replay-legend-row">
            <PlayerLegend players={round.players} hiddenPlayers={hiddenPlayers} onToggle={togglePlayer} />
            <button
              type="button"
              className="replay-calibration-toggle rajdhani"
              onClick={() => setShowCalibration((v) => !v)}
            >
              {showCalibration ? 'Hide calibration' : 'Calibrate'}
            </button>
          </div>
          {showCalibration && (
            <ReplayCalibrationPanel
              coneCalibration={calibrationOverride.coneCalibration}
              onChange={(coneCalibration) => setCalibrationOverride({ ...calibrationOverride, coneCalibration })}
              onReset={() => setCalibrationOverride({
                ...calibrationOverride,
                coneCalibration: getMapCalibration(map).coneCalibration,
              })}
            />
          )}
          <ReplayMapViewport
            calibration={calibrationOverride}
            players={round.players}
            hiddenPlayers={hiddenPlayers}
            elapsed={elapsed}
            focalUsername={focalUsername}
          />
          <ReplayControls
            elapsed={elapsed}
            durationS={round.duration_s}
            playing={playing}
            onPlayPause={() => setPlaying((p) => !p)}
            onScrub={(value) => { setPlaying(false); setElapsed(value) }}
          />
        </>
      )}

      <p className="replay-attribution mono">Map blueprint &copy; Ubisoft, non-commercial use</p>
    </div>
  )
}
