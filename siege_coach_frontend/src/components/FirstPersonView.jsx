import { useEffect, useState } from 'react'
import { activeHits } from '../utils/replayClip.js'
import { crosshairDots, projectDeg, visibleTargets } from '../utils/firstPerson.js'
import { frameAtElapsed } from '../utils/replayPlayback.js'
import { onMaskLoaded } from '../utils/lineOfSight.js'

// Rendering only: every angle and distance here comes from the same frames and shot rays the
// map panel draws, so the panel can never disagree with it or state a number of its own.
export default function FirstPersonView({
  players, focalUsername, opponentUsername, elapsed, width = 900, height = 500,
  hiddenPlayers = new Set(), mapName = null, victimUsername = null,
}) {
  // Re-render once a blueprint mask finishes loading; a paused panel has nothing else to
  // wake it, and would otherwise sit on 'uncertain' for every target.
  const [, bumpOnMask] = useState(0)
  useEffect(() => onMaskLoaded(() => bumpOnMask((n) => n + 1)), [])

  const focal = players?.find((p) => p.username.toLowerCase() === focalUsername?.toLowerCase())
  if (!focal) return null

  const cam = frameAtElapsed(focal.frames, elapsed)
  // The focal player drives the camera and is never in `others`, so hiding them from the
  // legend cannot blank their own view.
  const others = players.filter((p) => p !== focal && !hiddenPlayers.has(p.username))
  // No yaw at this frame means no facing to render from: the panel keeps its title so the view
  // still reads as present, but shows nothing it cannot place.
  // 'occluded' targets are dropped outright; 'uncertain' ones stay but read as unconfirmed,
  // so the panel never silently asserts a sightline the blueprint cannot support (#354).
  const targets = visibleTargets(focal, others, elapsed, width, height, { mapName, victimUsername })
    .filter((t) => t.visibility !== 'occluded')
  const dots = cam?.yaw == null
    ? []
    : crosshairDots(focal.shots, elapsed, cam.yaw, cam.pitch, width, height)
  const hitNow = new Set(activeHits([focal], elapsed).map((h) => h.target.toLowerCase()))
  // The horizon is level ground, so it sits as far below the aim point as the camera is
  // pitched up. It leaves the panel entirely at steep angles, which is correct. A parse with
  // no pitch falls back to level, where the horizon is the panel's vertical center.
  const horizonY = projectDeg(0, -(cam?.pitch ?? 0), width, height).y

  return (
    <svg
      className="replay-fpv"
      viewBox={`0 0 ${width} ${height}`}
      role="img"
      aria-label={`${focal.username}'s view`}
    >
      <rect x={0} y={0} width={width} height={height} className="replay-fpv-bg" />
      <line x1={0} y1={horizonY} x2={width} y2={horizonY} className="replay-fpv-horizon" />
      {targets.map((t) => (
        <g key={t.username}>
          <rect
            x={t.x - t.w / 2}
            y={t.y - t.h / 2}
            width={t.w}
            height={t.h}
            className={[
              'replay-fpv-target',
              `replay-fpv-target-${t.side === 'attack' ? 'attack' : 'defense'}`,
              t.dead ? 'replay-fpv-target-dead' : '',
              t.dimmed ? 'replay-fpv-target-dimmed' : '',
              t.visibility === 'uncertain' ? 'replay-fpv-target-unconfirmed' : '',
              t.username.toLowerCase() === opponentUsername?.toLowerCase()
                ? 'replay-fpv-target-opponent'
                : '',
              hitNow.has(t.username.toLowerCase()) ? 'replay-fpv-target-hit' : '',
            ].filter(Boolean).join(' ')}
          />
          <text
            x={t.x}
            y={t.y + t.h / 2 + 14}
            textAnchor="middle"
            className="replay-fpv-label mono"
          >
            {`${t.username} ${t.distance.toFixed(0)} m`}
          </text>
        </g>
      ))}
      <line
        x1={width / 2 - 16}
        y1={height / 2}
        x2={width / 2 + 16}
        y2={height / 2}
        className="replay-fpv-crosshair"
      />
      <line
        x1={width / 2}
        y1={height / 2 - 16}
        x2={width / 2}
        y2={height / 2 + 16}
        className="replay-fpv-crosshair"
      />
      {dots.map((d, i) => (
        <circle
          key={i}
          cx={d.x}
          cy={d.y}
          r={5}
          className={`replay-fpv-dot ${d.hit ? 'replay-fpv-dot-hit' : ''}`}
        />
      ))}
      <text x={12} y={20} className="replay-fpv-title rajdhani">
        {`${focal.username}'s view`}
      </text>
    </svg>
  )
}
