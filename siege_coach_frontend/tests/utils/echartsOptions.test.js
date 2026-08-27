// src/echartsOptions.test.js
import { describe, it, expect } from 'vitest'
import { buildOption } from '../../src/utils/echartsOptions.js'

const palette = {
  text: '#e8eaed', textDim: '#9aa3ad', border: '#2a3038', accent: '#f2a33c',
  chart2: '#5b8db8', good: '#46a758', bad: '#e5484d', panel: '#1b1f24',
  fontHeading: "'Rajdhani', sans-serif", fontMono: "'JetBrains Mono', monospace",
}

describe('buildOption', () => {
  it('radar: one axis per component, value series, max 100', () => {
    const opt = buildOption({
      kind: 'radar', title: 'X', total: 72,
      axes: [{ label: 'WIN RATE', value: 61 }, { label: 'KD', value: 70 }],
    }, palette)
    expect(opt.radar.indicator.map((i) => [i.name, i.max])).toEqual([
      ['WIN RATE', 100], ['KD', 100],
    ])
    expect(opt.series[0].data[0].value).toEqual([61, 70])
    expect(opt.tooltip).toBeDefined()
  })

  it('radar: renders the Impact Score total as a title in the accent color', () => {
    const opt = buildOption({
      kind: 'radar', title: 'X', total: 72,
      axes: [{ label: 'WIN RATE', value: 61 }, { label: 'KD', value: 70 }],
    }, palette)
    expect(opt.title.text).toBe('72')
    expect(opt.title.textStyle.color).toBe(palette.accent)
  })

  // Issue #213: an unanchored radar can't answer "is this good?" without a reference and
  // per-axis values in the tooltip.
  it('radar: adds a muted second series for a reference polygon when present', () => {
    const opt = buildOption({
      kind: 'radar', title: 'X', total: 72,
      axes: [{ label: 'WIN RATE', value: 61 }, { label: 'KD', value: 70 }],
      reference: { label: 'ROSTER AVG', values: [50, 62] },
    }, palette)
    expect(opt.series).toHaveLength(2)
    expect(opt.series[1].data[0].value).toEqual([50, 62])
    expect(opt.series[1].data[0].name).toBe('ROSTER AVG')
    // Muted: no fill, unlike the primary series' filled area.
    expect(opt.series[1].areaStyle).toBeUndefined()
  })

  it('radar: omits the second series entirely when no reference is present', () => {
    const opt = buildOption({
      kind: 'radar', title: 'X', total: 72,
      axes: [{ label: 'WIN RATE', value: 61 }, { label: 'KD', value: 70 }],
    }, palette)
    expect(opt.series).toHaveLength(1)
  })

  it('radar: tooltip formatter lists every axis value, including the reference', () => {
    const opt = buildOption({
      kind: 'radar', title: 'X', total: 72,
      axes: [{ label: 'WIN RATE', value: 61 }, { label: 'KD', value: 70 }],
      reference: { label: 'ROSTER AVG', values: [50, 62] },
    }, palette)
    const text = opt.tooltip.formatter({ value: [61, 70] })
    expect(text).toContain('WIN RATE')
    expect(text).toContain('61')
    expect(text).toContain('ROSTER AVG')
    expect(text).toContain('50')
  })

  // Two polygons were drawn with nothing on the chart saying which was which.
  it('radar: legend names both polygons, and the player series takes the seriesLabel', () => {
    const opt = buildOption({
      kind: 'radar', title: 'IMPACT SCORE — ACE', seriesLabel: 'ACE', total: 72,
      axes: [{ label: 'WIN RATE', value: 61 }, { label: 'KD', value: 70 }],
      reference: { label: 'ROSTER AVG', values: [50, 62] },
    }, palette)
    expect(opt.legend.data).toEqual(['ACE', 'ROSTER AVG'])
    expect(opt.series[0].data[0].name).toBe('ACE')
  })

  it('radar: legend lists the player polygon alone when there is no reference', () => {
    const opt = buildOption({
      kind: 'radar', title: 'IMPACT SCORE — ACE', seriesLabel: 'ACE', total: 72,
      axes: [{ label: 'WIN RATE', value: 61 }, { label: 'KD', value: 70 }],
    }, palette)
    expect(opt.legend.data).toEqual(['ACE'])
  })

  it('radar: falls back to the card title when no seriesLabel is set', () => {
    const opt = buildOption({
      kind: 'radar', title: 'X', total: 72,
      axes: [{ label: 'WIN RATE', value: 61 }, { label: 'KD', value: 70 }],
    }, palette)
    expect(opt.legend.data).toEqual(['X'])
  })

  // The rings were unlabeled, so a vertex halfway out meant nothing. Labeled on one axis
  // only: repeated on every axis they bury the polygon.
  it('radar: ticks the first axis alone so the rings carry a scale', () => {
    const opt = buildOption({
      kind: 'radar', title: 'X', total: 72,
      axes: [{ label: 'WIN RATE', value: 61 }, { label: 'KD', value: 70 }],
    }, palette)
    expect(opt.radar.splitNumber).toBe(4)
    expect(opt.radar.axisLabel.show).toBe(false)
    expect(opt.radar.indicator[0].axisLabel.show).toBe(true)
    expect(opt.radar.indicator[1].axisLabel).toBeUndefined()
  })

  // The share used to ride on the axis name, where it read as the player's own value.
  it('radar: tooltip names the weight share as a weight', () => {
    const opt = buildOption({
      kind: 'radar', title: 'X', total: 72,
      axes: [{ label: 'WIN RATE', value: 61, weightShare: 38 },
        { label: 'KD', value: 70, weightShare: 15 }],
    }, palette)
    const text = opt.tooltip.formatter({})
    expect(text).toContain('weight 38% of the score')
    expect(text).toContain('weight 15% of the score')
  })

  it('radar: tooltip states the axis value out of 100 so it does not read as a raw stat', () => {
    const opt = buildOption({
      kind: 'radar', title: 'X', total: 72,
      axes: [{ label: 'WIN RATE', value: 61 }],
    }, palette)
    expect(opt.tooltip.formatter({})).toContain('61 / 100')
  })

  it('radar: tooltip omits the weight clause for an axis with no weight share', () => {
    const opt = buildOption({
      kind: 'radar', title: 'X', total: 72,
      axes: [{ label: 'WIN RATE', value: 61 }],
    }, palette)
    expect(opt.tooltip.formatter({})).not.toContain('weight')
  })

  it('bars rows-variant: horizontal, category y-axis reversed so #1 is on top', () => {
    const opt = buildOption({
      kind: 'bars', title: 'K/D',
      rows: [{ label: 'Kaid', value: 1.5, display: '1.5' }, { label: 'Osa', value: 1.06, display: '1.06' }],
    }, palette)
    expect(opt.yAxis.type).toBe('category')
    expect(opt.yAxis.data).toEqual(['Kaid', 'Osa'])
    expect(opt.yAxis.inverse).toBe(true)
    expect(opt.series[0].data).toEqual([1.5, 1.06])
  })

  it('bars rows-variant: widens the right grid padding so value labels do not clip', () => {
    const opt = buildOption({
      kind: 'bars', title: 'K/D',
      rows: [{ label: 'Kaid', value: 1.5, display: '1.5' }, { label: 'Osa', value: 1.06, display: '1.06' }],
    }, palette)
    expect(opt.grid.right).toBe(40)
  })

  // Issue #206: the weakest map(s) get a per-bar 'bad' tone instead of being sorted to the
  // top -- every other bars card stays highest-value-first, so charts read consistently.
  it('bars rows-variant: a toned row gets a per-point itemStyle override', () => {
    const opt = buildOption({
      kind: 'bars', title: 'MAP ACCURACY',
      rows: [
        { label: 'Oregon', value: 60, display: '60%' },
        { label: 'Kafe', value: 10, display: '10%', tone: 'bad' },
      ],
    }, palette)
    expect(opt.series[0].data[0]).toBe(60)
    expect(opt.series[0].data[1]).toEqual({ value: 10, itemStyle: { color: palette.bad } })
  })

  it('bars rows-variant: renders icon rich-labels on the y-axis when rows carry icons', () => {
    const opt = buildOption({
      kind: 'bars', title: 'K/D',
      rows: [
        { label: 'Kaid', value: 1.5, display: '1.5', icon: '/icons/kaid.svg' },
        { label: 'Osa', value: 1.06, display: '1.06', icon: null },
      ],
    }, palette)
    expect(opt.yAxis.data).toEqual(['Kaid', 'Osa']) // unchanged: plain category labels
    expect(opt.yAxis.axisLabel.formatter('Kaid', 0)).toContain('icon0')
    expect(opt.yAxis.axisLabel.formatter('Osa', 1)).toBe('Osa') // no icon -> plain text
    expect(opt.yAxis.axisLabel.rich.icon0.backgroundColor.image).toBe('/icons/kaid.svg')
    expect(opt.yAxis.axisLabel.rich.icon1).toBeUndefined() // no rich style built for a null icon
  })

  it('bars rows-variant: no icons present -> axisLabel has no rich/formatter added', () => {
    const opt = buildOption({
      kind: 'bars', title: 'K/D',
      rows: [{ label: 'Kaid', value: 1.5, display: '1.5' }, { label: 'Osa', value: 1.06, display: '1.06' }],
    }, palette)
    expect(opt.yAxis.axisLabel.rich).toBeUndefined()
    expect(opt.yAxis.axisLabel.formatter).toBeUndefined()
  })

  it('bars grouped-variant: vertical, one series per name, kills green deaths red', () => {
    const opt = buildOption({
      kind: 'bars', title: 'KILLS VS DEATHS BY ROUND',
      x: ['R1', 'R2'], series: [
        { name: 'Kills', values: [1, 0] }, { name: 'Deaths', values: [1, 0] },
      ],
    }, palette)
    expect(opt.xAxis.data).toEqual(['R1', 'R2'])
    expect(opt.series.map((s) => s.name)).toEqual(['Kills', 'Deaths'])
    expect(opt.series[0].itemStyle.color).toBe(palette.good)
    expect(opt.series[1].itemStyle.color).toBe(palette.bad)
  })

  it('bars grouped-variant: keeps the base grid right padding', () => {
    const opt = buildOption({
      kind: 'bars', title: 'KILLS VS DEATHS BY ROUND',
      x: ['R1', 'R2'], series: [
        { name: 'Kills', values: [1, 0] }, { name: 'Deaths', values: [1, 0] },
      ],
    }, palette)
    expect(opt.grid.right).toBe(8)
  })

  it('line: single shared y-axis regardless of series count (no independently-scaled dual axis)', () => {
    const opt = buildOption({
      kind: 'line', title: 'SEASON TREND',
      x: ['S1', 'S2'], series: [
        { name: 'K/D', values: [1.0, 1.2] }, { name: 'RP', values: [1500, 3600] },
      ],
    }, palette)
    expect(opt.yAxis.type).toBe('value')
    expect(Array.isArray(opt.yAxis)).toBe(false)
    expect(opt.series.every((s) => s.yAxisIndex === undefined)).toBe(true)
    expect(opt.series.every((s) => s.type === 'line')).toBe(true)
  })

  // Issue #142: tierLines marks RP tier-threshold crossings directly on the line.
  it('line: renders tierLines as horizontal markLines on the first series only', () => {
    const opt = buildOption({
      kind: 'line', title: 'RANK POINTS',
      x: ['S1', 'S2'], series: [{ name: 'RP', values: [1500, 3600] }],
      tierLines: [{ label: 'PLATINUM', value: 3000 }],
    }, palette)
    expect(opt.series[0].markLine.data).toEqual([
      { yAxis: 3000, name: 'PLATINUM', label: expect.objectContaining({ formatter: 'PLATINUM' }) },
    ])
    expect(opt.series[0].markLine.symbol).toBe('none')
  })

  it('line: omits markLine entirely when tierLines is absent', () => {
    const opt = buildOption({
      kind: 'line', title: 'K/D RATIO',
      x: ['S1', 'S2'], series: [{ name: 'K/D', values: [1.0, 1.2] }],
    }, palette)
    expect(opt.series[0].markLine).toBeUndefined()
  })
  it('spray: one line series per burst on symmetric value axes sized to the 95th percentile', () => {
    const points = (y) => [[0, 0], [0, y]]
    // Nineteen bursts reaching 3 degrees and one reaching 30: the 95th percentile ignores the outlier.
    const bursts = [...Array(19)].map(() => ({ points: points(3), kill: false }))
    bursts.push({ points: points(30), kill: true })
    const opt = buildOption({ kind: 'spray', title: 'PDW9', subtitle: 's', bursts }, palette)
    expect(opt.series).toHaveLength(20)
    expect(opt.series.every((s) => s.type === 'line' && s.symbol === 'none')).toBe(true)
    expect(opt.xAxis.min).toBe(-3)
    expect(opt.xAxis.max).toBe(3)
    expect(opt.yAxis.min).toBe(-3)
    expect(opt.yAxis.max).toBe(3)
    // Kill bursts take the good tone; the rest the accent at low opacity.
    expect(opt.series[19].lineStyle.color).toBe(palette.good)
    expect(opt.series[0].lineStyle.color).toBe(palette.accent)
    expect(opt.series[0].lineStyle.opacity).toBeLessThan(0.5)
  })

  it('spray: axis half-width never drops under 2 degrees', () => {
    const bursts = [{ points: [[0, 0], [0.1, 0.2]], kill: false }]
    const opt = buildOption({ kind: 'spray', title: 'X', subtitle: 's', bursts }, palette)
    expect(opt.xAxis.max).toBe(2)
    expect(opt.yAxis.min).toBe(-2)
  })

  it('spray: breaks the closing scale hint onto its own line so the caption does not clip', () => {
    const subtitle = '40 of 46 bursts, 2.8° drift, 2.4° spread, 1° is 17 cm at 10 m'
    const opt = buildOption({ kind: 'spray', title: 'X', subtitle, bursts: [{ points: [[0, 0]], kill: false }] }, palette)
    expect(opt.title.subtext).toBe('40 of 46 bursts, 2.8° drift, 2.4° spread,\n1° is 17 cm at 10 m')
  })

  it('spray: carries the subtitle and the muzzle climb label', () => {
    const opt = buildOption({ kind: 'spray', title: 'X', subtitle: 'hello', bursts: [{ points: [[0, 0]], kill: false }] }, palette)
    expect(opt.title.subtext).toBe('hello')
    expect(JSON.stringify(opt)).toContain('muzzle climb')
  })
})
