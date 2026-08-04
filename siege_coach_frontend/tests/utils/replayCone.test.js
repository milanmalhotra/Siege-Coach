import { describe, it, expect } from 'vitest'
import { conePoints } from '../../src/components/ReplayMapViewport.jsx'

describe('conePoints', () => {
  it('produces three comma/space-separated coordinate pairs', () => {
    const points = conePoints(100, 100, 0)
    const pairs = points.trim().split(' ')
    expect(pairs).toHaveLength(3)
    pairs.forEach((pair) => expect(pair.split(',')).toHaveLength(2))
  })

  it('starts at the token center', () => {
    const points = conePoints(50, 60, 90)
    const [origin] = points.trim().split(' ')
    expect(origin).toBe('50,60')
  })
})
