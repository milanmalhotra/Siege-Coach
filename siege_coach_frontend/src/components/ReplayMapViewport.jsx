import { operatorIconUrl } from '../utils/operatorIcons.js'
import { selectFloor } from '../utils/replayFloors.js'
import { worldToMapPixel, calibrateYawDeg } from '../utils/mapCalibration.js'
import { frameAtElapsed, isDead, isFiring } from '../utils/replayPlayback.js'
import deathSkullUrl from '../../resources/misc/Death_skull.svg'

const VIEWPORT_W = 1600
const VIEWPORT_H = 900
const TOKEN_RADIUS = 16
const CONE_LENGTH = 60
const CONE_HALF_ANGLE_DEG = 45
const CHEVRON_HALF_WIDTH = 5
const CHEVRON_HEIGHT = 3
const FIRING_RING_RADIUS = TOKEN_RADIUS + 4

// Exported (not just used internally) so it's unit-testable as pure geometry -- no vitest
// component-rendering setup exists in this package, so this is the one piece of this file's
// logic that gets automated coverage; the rest is checked manually (see the implementation plan).
// A real pie-slice/sector (rounded outer edge via an SVG arc), not a flat-topped triangle --
// matches r6-rec-parser's own visualization POC's cone shape.
export function conePath(px, py, yawDeg) {
  const yawRad = (yawDeg * Math.PI) / 180
  const leftRad = yawRad - (CONE_HALF_ANGLE_DEG * Math.PI) / 180
  const rightRad = yawRad + (CONE_HALF_ANGLE_DEG * Math.PI) / 180
  const leftX = px + CONE_LENGTH * Math.sin(leftRad)
  const leftY = py - CONE_LENGTH * Math.cos(leftRad)
  const rightX = px + CONE_LENGTH * Math.sin(rightRad)
  const rightY = py - CONE_LENGTH * Math.cos(rightRad)
  return `M ${px} ${py} L ${leftX} ${leftY} A ${CONE_LENGTH} ${CONE_LENGTH} 0 0 1 ${rightX} ${rightY} Z`
}

// Open "^"/"v" chevron (two strokes meeting at a point), not a filled triangle glyph -- drawn
// as a polyline (stroked, unfilled) so it reads as a direction indicator, not another token.
export function chevronPoints(cx, cy, direction) {
  const sign = direction === 'above' ? 1 : -1
  return [
    `${cx - CHEVRON_HALF_WIDTH},${cy + sign * CHEVRON_HEIGHT}`,
    `${cx},${cy - sign * CHEVRON_HEIGHT}`,
    `${cx + CHEVRON_HALF_WIDTH},${cy + sign * CHEVRON_HEIGHT}`,
  ].join(' ')
}

export default function ReplayMapViewport({ calibration, players, hiddenPlayers, elapsed, focalUsername, showZLabels }) {
  const focalPlayer = players.find((p) => p.username.toLowerCase() === focalUsername?.toLowerCase())
  const focalFrame = focalPlayer ? frameAtElapsed(focalPlayer.frames, elapsed) : null
  const floor = selectFloor(calibration.floors, focalFrame?.z)

  return (
    <svg className="replay-map-viewport" viewBox={`0 0 ${VIEWPORT_W} ${VIEWPORT_H}`}>
      <image href={floor.image} x={0} y={0} width={VIEWPORT_W} height={VIEWPORT_H} />
      {players
        .filter((p) => !hiddenPlayers.has(p.username))
        .map((p, i) => {
          const frame = frameAtElapsed(p.frames, elapsed)
          if (!frame) return null
          const { px, py } = worldToMapPixel(frame.x, frame.y, calibration)
          const dead = isDead(p.death, elapsed)
          const firing = !dead && isFiring(p.shot_times, elapsed)
          const iconUrl = dead ? deathSkullUrl : operatorIconUrl(p.operator)
          const sideSuffix = p.side === 'attack' ? 'attack' : 'defense'
          const ringClass = `replay-token-ring-${sideSuffix}`
          const isFocal = p.username.toLowerCase() === focalUsername?.toLowerCase()
          const coneGradientId = `replay-cone-gradient-${i}`
          // Two players standing "next to each other" on screen can be on entirely different
          // floors (x,y alone don't capture that) -- dim anyone not on the currently-displayed
          // floor and mark which direction they actually are, so it doesn't read as a
          // same-floor engagement that never happens.
          const playerFloor = selectFloor(calibration.floors, frame.z)
          const offFloor = playerFloor.id !== floor.id
          const floorDirection = frame.z >= floor.maxZ ? 'above' : frame.z < floor.minZ ? 'below' : null
          return (
            <g key={p.username}>
              <g className={`replay-token ${offFloor ? 'replay-token-off-floor' : ''}`}>
                {!dead && frame.yaw != null && (
                  <>
                    <radialGradient
                      id={coneGradientId}
                      cx={px}
                      cy={py}
                      r={CONE_LENGTH}
                      gradientUnits="userSpaceOnUse"
                    >
                      <stop offset="0%" className={`replay-token-cone-stop-inner-${sideSuffix}`} />
                      <stop offset="60%" className={`replay-token-cone-stop-mid-${sideSuffix}`} />
                      <stop offset="100%" className={`replay-token-cone-stop-outer-${sideSuffix}`} />
                    </radialGradient>
                    <path
                      className="replay-token-cone"
                      fill={`url(#${coneGradientId})`}
                      d={conePath(px, py, calibrateYawDeg(frame.yaw, calibration.coneCalibration))}
                    />
                  </>
                )}
                <circle
                  cx={px}
                  cy={py}
                  r={TOKEN_RADIUS}
                  className={[
                    'replay-token-circle',
                    ringClass,
                    dead ? 'replay-token-dead' : '',
                    isFocal ? 'replay-token-focal' : '',
                  ].filter(Boolean).join(' ')}
                />
                {iconUrl && (
                  <image
                    href={iconUrl}
                    x={px - TOKEN_RADIUS * 0.75}
                    y={py - TOKEN_RADIUS * 0.75}
                    width={TOKEN_RADIUS * 1.5}
                    height={TOKEN_RADIUS * 1.5}
                  />
                )}
                {firing && (
                  <circle
                    cx={px}
                    cy={py}
                    r={FIRING_RING_RADIUS}
                    className={`replay-token-firing-ring replay-token-firing-ring-${sideSuffix}`}
                  />
                )}
              </g>
              {offFloor && floorDirection && (
                <polyline
                  points={chevronPoints(px + TOKEN_RADIUS + 8, py - TOKEN_RADIUS, floorDirection)}
                  className={`replay-token-floor-arrow replay-token-floor-arrow-${sideSuffix}`}
                  fill="none"
                />
              )}
              {showZLabels && (
                <text
                  x={px}
                  y={py + TOKEN_RADIUS + 14}
                  textAnchor="middle"
                  className="mono replay-token-z-label"
                >
                  {frame.z.toFixed(2)}
                </text>
              )}
            </g>
          )
        })}
    </svg>
  )
}
