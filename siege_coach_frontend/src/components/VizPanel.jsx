import RadarChart from './charts/RadarChart.jsx'
import GaugeTiles from './charts/GaugeTiles.jsx'
import BarRows from './charts/BarRows.jsx'
import DataTable from './charts/DataTable.jsx'

const RENDERERS = {
  radar: RadarChart,
  gauges: GaugeTiles,
  bars: BarRows,
  table: DataTable,
}

export default function VizPanel({ spec }) {
  if (!spec) {
    return (
      <div className="viz-empty rajdhani">Ask something to see visuals</div>
    )
  }
  return (
    <>
      <p className="rajdhani viz-header">{spec.title}</p>
      <div className="viz-grid">
        {spec.cards.map((card, i) => {
          const Renderer = RENDERERS[card.kind]
          const spanBoth = spec.cards.length === 1 ||
            (i === spec.cards.length - 1 && i % 2 === 0)
          return (
            <div key={i} className={`viz-card ${spanBoth ? 'viz-card-wide' : ''}`}>
              {card.title && <p className="rajdhani card-title">{card.title}</p>}
              <Renderer card={card} />
            </div>
          )
        })}
      </div>
    </>
  )
}
