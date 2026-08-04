import { operatorIconUrl } from '../utils/operatorIcons.js'
import { selectFloor } from '../utils/replayFloors.js'
import { worldToMapPixel, calibrateYawDeg } from '../utils/mapCalibration.js'
import { frameAtElapsed, isDead } from '../utils/replayPlayback.js'
import deathSkullUrl from '../../resources/misc/Death_skull.svg'

const VIEWPORT_W = 1600
const VIEWPORT_H = 900
const TOKEN_RADIUS = 16
const CONE_LENGTH = 60
const CONE_HALF_ANGLE_DEG = 45

// Exported (not just used internally) so it's unit-testable as pure geometry -- no vitest
// component-rendering setup exists in this package, so this is the one piece of this file's
// logic that gets automated coverage; the rest is checked manually (see the implementation plan).
export function conePoints(px, py, yawDeg) {
  const yawRad = (yawDeg * Math.PI) / 180
  const leftRad = yawRad - (CONE_HALF_ANGLE_DEG * Math.PI) / 180
  const rightRad = yawRad + (CONE_HALF_ANGLE_DEG * Math.PI) / 180
  const leftX = px + CONE_LENGTH * Math.sin(leftRad)
  const leftY = py - CONE_LENGTH * Math.cos(leftRad)
  const rightX = px + CONE_LENGTH * Math.sin(rightRad)
  const rightY = py - CONE_LENGTH * Math.cos(rightRad)
  return `${px},${py} ${leftX},${leftY} ${rightX},${rightY}`
}

export default function ReplayMapViewport({ calibration, players, hiddenPlayers, elapsed, focalUsername }) {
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
          const iconUrl = dead ? deathSkullUrl : operatorIconUrl(p.operator)
          const ringClass = p.side === 'attack' ? 'replay-token-ring-attack' : 'replay-token-ring-defense'
          const isFocal = p.username.toLowerCase() === focalUsername?.toLowerCase()
          const coneGradientId = `replay-cone-gradient-${i}`
          return (
            <g key={p.username} className="replay-token">
              {!dead && frame.yaw != null && (
                <>
                  <radialGradient
                    id={coneGradientId}
                    cx={px}
                    cy={py}
                    r={CONE_LENGTH}
                    gradientUnits="userSpaceOnUse"
                  >
                    <stop offset="0%" className="replay-token-cone-stop-inner" />
                    <stop offset="100%" className="replay-token-cone-stop-outer" />
                  </radialGradient>
                  <polygon
                    className="replay-token-cone"
                    fill={`url(#${coneGradientId})`}
                    points={conePoints(px, py, calibrateYawDeg(frame.yaw, calibration.coneCalibration))}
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
            </g>
          )
        })}
    </svg>
  )
}
