import { radarPoints, radarRing, labelPos } from './radarGeometry.js'

const CX = 130
const CY = 115
const R = 95

export default function RadarChart({ card }) {
  const { total, axes } = card
  const n = axes.length
  const values = axes.map((a) => a.value)

  return (
    <div className="radar-chart">
      <p className="rajdhani radar-total">{total}</p>
      <svg viewBox="0 0 260 230" width="260" height="230">
        <polygon points={radarRing(n, CX, CY, R)} fill="none" stroke="var(--border)" />
        <polygon points={radarRing(n, CX, CY, (2 * R) / 3)} fill="none" stroke="var(--border)" />
        <polygon points={radarRing(n, CX, CY, R / 3)} fill="none" stroke="var(--border)" />
        {axes.map((_, i) => {
          const [x, y] = radarRing(n, CX, CY, R)
            .split(' ')
            [i].split(',')
            .map(Number)
          return (
            <line
              key={i}
              x1={CX}
              y1={CY}
              x2={x}
              y2={y}
              stroke="var(--border)"
            />
          )
        })}
        <polygon
          points={radarPoints(values, CX, CY, R)}
          fill="var(--accent)"
          fillOpacity="0.25"
          stroke="var(--accent)"
          strokeWidth="1.5"
        />
        {axes.map((axis, i) => {
          const { x, y, anchor } = labelPos(i, n, CX, CY, R + 14)
          return (
            <text
              key={i}
              x={x}
              y={y}
              textAnchor={anchor}
              dominantBaseline="middle"
              className="rajdhani radar-label"
            >
              {axis.label}
            </text>
          )
        })}
      </svg>
    </div>
  )
}
