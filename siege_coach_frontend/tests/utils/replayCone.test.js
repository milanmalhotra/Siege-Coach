import { describe, it, expect } from 'vitest'
import { conePath, chevronPoints } from '../../src/components/ReplayMapViewport.jsx'

const CONE_LENGTH = 60
const CONE_HALF_ANGLE_DEG = 45

function parseConePath(path) {
  const match = path.match(
    /^M ([\d.-]+) ([\d.-]+) L ([\d.-]+) ([\d.-]+) A ([\d.-]+) ([\d.-]+) 0 0 1 ([\d.-]+) ([\d.-]+) Z$/
  )
  return match ? match.slice(1).map(Number) : null
}

describe('conePath', () => {
  it('starts at the token center, arcs between the two side points at the cone radius, and closes', () => {
    const [mx, my, lx, ly, arcRx, arcRy, rx, ry] = parseConePath(conePath(100, 100, 0))
    expect(mx).toBe(100)
    expect(my).toBe(100)
    expect(arcRx).toBe(CONE_LENGTH)
    expect(arcRy).toBe(CONE_LENGTH)

    const halfRad = (CONE_HALF_ANGLE_DEG * Math.PI) / 180
    expect(lx).toBeCloseTo(100 - CONE_LENGTH * Math.sin(halfRad))
    expect(ly).toBeCloseTo(100 - CONE_LENGTH * Math.cos(halfRad))
    expect(rx).toBeCloseTo(100 + CONE_LENGTH * Math.sin(halfRad))
    expect(ry).toBeCloseTo(100 - CONE_LENGTH * Math.cos(halfRad))
  })

  it('rotates the arc endpoints to follow yaw', () => {
    const [, , lx90, ly90, , , rx90, ry90] = parseConePath(conePath(0, 0, 90))
    // At yaw=90 the cone points "right" (+x); left/right endpoints straddle that direction.
    expect(lx90).toBeGreaterThan(0)
    expect(rx90).toBeGreaterThan(0)
    expect(ly90).toBeLessThan(ry90) // left point rotated toward -y relative to right point
  })
})

function parseChevron(points) {
  return points.trim().split(' ').map((pair) => pair.split(',').map(Number))
}

describe('chevronPoints', () => {
  it('draws an open "^" (tip above the two base points) for "above"', () => {
    const [[lx, ly], [tx, ty], [rx, ry]] = parseChevron(chevronPoints(100, 100, 'above'))
    expect(ty).toBeLessThan(ly) // tip is higher (smaller y) than the base
    expect(ty).toBeLessThan(ry)
    expect(tx).toBe(100)
    expect(lx).toBeLessThan(tx)
    expect(rx).toBeGreaterThan(tx)
  })

  it('draws an open "v" (tip below the two base points) for "below"', () => {
    const [[, ly], [, ty], [, ry]] = parseChevron(chevronPoints(100, 100, 'below'))
    expect(ty).toBeGreaterThan(ly) // tip is lower (larger y) than the base
    expect(ty).toBeGreaterThan(ry)
  })
})
