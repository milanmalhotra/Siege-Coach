import ReactECharts from 'echarts-for-react'
import { buildOption } from '../../utils/echartsOptions.js'

// The radar is taller than it reads: its legend sits inside the chart box, below the plot.
const HEIGHTS = { radar: 300, bars: 220, line: 240, spray: 260 }

function cssVar(name) {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim()
}

export default function EChart({ card }) {
  // Read at render time: App re-renders on theme toggle, so options track the theme.
  const palette = {
    text: cssVar('--text'), textDim: cssVar('--text-dim'), border: cssVar('--border'),
    accent: cssVar('--accent'), chart2: cssVar('--chart-2'), good: cssVar('--good'),
    bad: cssVar('--error'), panel: cssVar('--panel'),
    fontHeading: cssVar('--font-heading'), fontMono: cssVar('--font-mono'),
  }
  return (
    <ReactECharts
      option={buildOption(card, palette)}
      notMerge
      style={{ height: HEIGHTS[card.kind] ?? 240, width: '100%' }}
    />
  )
}
