// Pure option builders -- no echarts import, no DOM. EChart.jsx supplies the palette
// from CSS custom properties at render time so options follow the active theme.

const GROUP_COLORS = { Kills: 'good', Deaths: 'bad' }

function axisText(palette) {
  return { color: palette.textDim, fontFamily: palette.fontMono, fontSize: 11 }
}

function baseGrid(palette) {
  return {
    tooltip: { trigger: 'axis', backgroundColor: palette.panel,
      borderColor: palette.border, textStyle: { color: palette.text } },
    grid: { left: 8, right: 8, top: 24, bottom: 4, containLabel: true },
  }
}

function radarTickLabel(palette) {
  return { show: true, showMinLabel: false, color: palette.textDim,
    fontFamily: palette.fontMono, fontSize: 9, backgroundColor: 'transparent' }
}

// Ignores the hovered params and always lists every axis for both series (issue #213) --
// a per-vertex tooltip would only ever show one point at a time, defeating the "is this
// good?" comparison the reference polygon exists for.
function radarTooltipFormatter(card) {
  return () => {
    const lines = card.axes.map((a, i) => {
      const ref = card.reference ? ` (${card.reference.label} ${card.reference.values[i]})` : ''
      // The word "weight" has to travel with the share: beside a metric name on its own it
      // reads as the player's value for that metric.
      const weight = a.weightShare != null ? ` · weight ${a.weightShare}% of the score` : ''
      // "/ 100" because the plotted value is a 0-100 index, not the raw stat the prose quotes.
      return `${a.label}: ${a.value} / 100${ref}${weight}`
    })
    return lines.join('<br/>')
  }
}

function radarOption(card, palette) {
  const playerName = card.seriesLabel ?? card.title
  const series = [{
    type: 'radar',
    itemStyle: { color: palette.accent },
    data: [{
      value: card.axes.map((a) => a.value),
      name: playerName,
      areaStyle: { color: palette.accent, opacity: 0.25 },
      lineStyle: { color: palette.accent },
      itemStyle: { color: palette.accent },
    }],
  }]
  if (card.reference) {
    // No areaStyle -- an outline only, so the reference polygon reads as a muted baseline
    // rather than competing with the primary polygon's filled area.
    series.push({
      type: 'radar',
      itemStyle: { color: palette.textDim },
      data: [{
        value: card.reference.values,
        name: card.reference.label,
        lineStyle: { color: palette.textDim, type: 'dashed' },
        itemStyle: { color: palette.textDim },
      }],
    })
  }
  return {
    title: {
      text: String(card.total),
      right: 8,
      top: 0,
      textStyle: { color: palette.accent, fontSize: 22, fontWeight: 700, fontFamily: palette.fontHeading },
    },
    tooltip: { backgroundColor: palette.panel, borderColor: palette.border,
      textStyle: { color: palette.text }, formatter: radarTooltipFormatter(card) },
    // Names both polygons: the chart draws two and nothing else says which is the player
    // and which the baseline.
    legend: {
      data: card.reference ? [playerName, card.reference.label] : [playerName],
      bottom: 0,
      itemGap: 18,
      icon: 'roundRect',
      textStyle: axisText(palette),
    },
    radar: {
      // Ring ticks on the first axis only. Without them a vertex position carries no scale;
      // repeated on all six axes they bury the polygon.
      indicator: card.axes.map((a, i) => (i === 0
        ? { name: a.label, max: 100, axisLabel: radarTickLabel(palette) }
        : { name: a.label, max: 100 })),
      // Pulled in from the default 75% and lifted off center to clear the legend below.
      radius: '58%',
      center: ['50%', '46%'],
      axisName: axisText(palette),
      // 4 splits gives 25/50/75/100, which stays legible at this chart height.
      splitNumber: 4,
      axisLabel: { show: false },
      splitLine: { lineStyle: { color: palette.border } },
      splitArea: { show: false },
      axisLine: { lineStyle: { color: palette.border } },
    },
    series,
  }
}

function barsRowsOption(card, palette) {
  const base = baseGrid(palette)
  const hasIcons = card.rows.some((r) => r.icon)
  const rich = {}
  if (hasIcons) {
    card.rows.forEach((r, i) => {
      if (r.icon) rich[`icon${i}`] = { height: 16, backgroundColor: { image: r.icon }, align: 'center' }
    })
  }
  const axisLabel = hasIcons
    ? {
        ...axisText(palette),
        rich,
        formatter: (value, index) => (card.rows[index]?.icon ? `{icon${index}| } ${value}` : value),
      }
    : axisText(palette)
  return {
    ...base,
    grid: { ...base.grid, right: 40 },
    xAxis: { type: 'value', axisLabel: axisText(palette),
      splitLine: { lineStyle: { color: palette.border } } },
    yAxis: { type: 'category', data: card.rows.map((r) => r.label), inverse: true, axisLabel },
    series: [{
      type: 'bar',
      // A toned row (e.g. the weakest map, issue #206) gets its own itemStyle override;
      // every other row stays a plain number, matching every bars card without tones.
      data: card.rows.map((r) => (r.tone ? { value: r.value, itemStyle: { color: palette[r.tone] } } : r.value)),
      itemStyle: { color: palette.accent },
      label: { show: true, position: 'right', color: palette.text,
        formatter: ({ dataIndex }) => card.rows[dataIndex].display },
    }],
  }
}

function barsGroupedOption(card, palette) {
  return {
    ...baseGrid(palette),
    legend: { textStyle: axisText(palette), top: 0 },
    xAxis: { type: 'category', data: card.x, axisLabel: axisText(palette) },
    yAxis: { type: 'value', axisLabel: axisText(palette), minInterval: 1,
      splitLine: { lineStyle: { color: palette.border } } },
    series: card.series.map((s, i) => ({
      type: 'bar',
      name: s.name,
      data: s.values,
      itemStyle: { color: palette[GROUP_COLORS[s.name]] ?? (i === 0 ? palette.accent : palette.chart2) },
    })),
  }
}

function lineOption(card, palette) {
  const colors = [palette.accent, palette.chart2]
  return {
    ...baseGrid(palette),
    legend: { textStyle: axisText(palette), top: 0 },
    xAxis: { type: 'category', data: card.x, axisLabel: axisText(palette) },
    // A single shared axis, regardless of series count -- independently auto-scaled axes per
    // series is the dual-axis trap that can visually fabricate correlation (issue #136).
    yAxis: { type: 'value', axisLabel: axisText(palette), scale: true,
      splitLine: { lineStyle: { color: palette.border } } },
    series: card.series.map((s, i) => ({
      type: 'line',
      name: s.name,
      data: s.values,
      symbol: 'circle',
      symbolSize: 6,
      lineStyle: { color: colors[i % colors.length] },
      itemStyle: { color: colors[i % colors.length] },
      // Rank-tier crossings (issue #142) -- only ever set on card.tierLines' own series
      // (RANK POINTS), never K/D, which has no tier notion. symbol: 'none' drops the
      // default arrowhead decoration; the label sits on the line itself, no legend entry.
      ...(i === 0 && card.tierLines ? {
        markLine: {
          symbol: 'none',
          lineStyle: { color: palette.textDim, type: 'dashed' },
          label: { color: palette.textDim, fontFamily: palette.fontMono, fontSize: 10 },
          data: card.tierLines.map((t) => ({
            yAxis: t.value, name: t.label,
            label: { formatter: t.label, position: 'insideEndTop' },
          })),
        },
      } : {}),
    })),
  }
}

// Symmetric axes sized to the 95th percentile of every point's absolute excursion, so one
// wild burst does not shrink the rest into the origin. Never under 2 degrees.
function sprayHalfWidth(bursts) {
  const excursions = bursts
    .flatMap((b) => b.points.flatMap((p) => [Math.abs(p[0]), Math.abs(p[1])]))
    .sort((a, b) => a - b)
  if (!excursions.length) return 2
  const p95 = excursions[Math.min(excursions.length - 1, Math.floor(excursions.length * 0.95))]
  return Math.max(2, Math.ceil(p95))
}

// ECharts title text never wraps, so the whole subtitle on one line overruns a half-width
// card and clips at both ends. The closing scale hint starts at the last comma and reads
// fine on its own line.
function sprayCaption(subtitle) {
  const cut = subtitle.lastIndexOf(', ')
  return cut === -1 ? subtitle : `${subtitle.slice(0, cut + 1)}\n${subtitle.slice(cut + 2)}`
}

function sprayOption(card, palette) {
  const half = sprayHalfWidth(card.bursts)
  const axis = (name) => ({
    type: 'value', min: -half, max: half, name, nameLocation: 'middle', nameGap: 18,
    nameTextStyle: { ...axisText(palette), fontSize: 10 },
    axisLabel: axisText(palette),
    splitLine: { lineStyle: { color: palette.border } },
  })
  return {
    title: {
      text: 'muzzle climb', subtext: sprayCaption(card.subtitle), left: 'center', top: 0,
      textStyle: { color: palette.textDim, fontFamily: palette.fontMono, fontSize: 10 },
      subtextStyle: { color: palette.textDim, fontFamily: palette.fontMono, fontSize: 10 },
    },
    // Square plot so a degree of yaw is as long as a degree of pitch.
    grid: { left: 'center', top: 58, width: 176, height: 176 },
    xAxis: axis('yaw (deg)'),
    yAxis: axis('pitch (deg)'),
    series: card.bursts.map((b) => ({
      type: 'line', data: b.points, symbol: 'none', silent: true,
      // Points [dyaw, dpitch] are already offsets from each burst's own first bullet, so
      // every path starts at the origin and overlap darkens where sprays agree.
      lineStyle: b.kill
        ? { color: palette.good, width: 1.2, opacity: 0.8 }
        : { color: palette.accent, width: 1, opacity: 0.3 },
      // Dashed crosshair through the origin on the first series only.
      ...(b === card.bursts[0] ? {
        markLine: {
          silent: true, symbol: 'none',
          lineStyle: { color: palette.textDim, type: 'dashed', opacity: 0.6 },
          label: { show: false },
          data: [{ xAxis: 0 }, { yAxis: 0 }],
        },
      } : {}),
    })),
  }
}

export function buildOption(card, palette) {
  let option
  if (card.kind === 'radar') option = radarOption(card, palette)
  else if (card.kind === 'line') option = lineOption(card, palette)
  else if (card.kind === 'bars') option = card.rows ? barsRowsOption(card, palette) : barsGroupedOption(card, palette)
  else if (card.kind === 'spray') option = sprayOption(card, palette)
  else throw new Error(`No ECharts option builder for card kind: ${card.kind}`)

  // Lets ECharts auto-generate a text description of the chart for screen readers --
  // chart-only answers otherwise convey zero information to assistive tech.
  return { ...option, aria: { enabled: true } }
}
