import { describe, it, expect } from 'vitest'
import { radarPoints, radarRing } from './radarGeometry.js'

describe('radarGeometry', () => {
  it('puts the first full-value vertex at 12 o\'clock', () => {
    const pts = radarPoints([100, 100, 100, 100], 100, 100, 80)
    const [x, y] = pts.split(' ')[0].split(',').map(Number)
    expect(x).toBeCloseTo(100)
    expect(y).toBeCloseTo(20)
  })
  it('scales a 50 value to half the radius', () => {
    const pts = radarPoints([50, 100, 100], 100, 100, 80)
    const [, y] = pts.split(' ')[0].split(',').map(Number)
    expect(y).toBeCloseTo(60)
  })
  it('ring returns n vertices', () => {
    expect(radarRing(5, 100, 100, 80).split(' ')).toHaveLength(5)
  })
})
