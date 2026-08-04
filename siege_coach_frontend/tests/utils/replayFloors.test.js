import { describe, it, expect } from 'vitest'
import { selectFloor } from '../../src/utils/replayFloors.js'

describe('selectFloor', () => {
  it('returns the single floor when only one is configured', () => {
    const floors = [{ id: '1F', image: 'x.jpg', minZ: -Infinity, maxZ: Infinity }]
    expect(selectFloor(floors, 3.5).id).toBe('1F')
    expect(selectFloor(floors, null).id).toBe('1F')
  })

  it('picks the floor whose z-range contains the given z', () => {
    const floors = [
      { id: 'B', image: 'b.jpg', minZ: -10, maxZ: 0 },
      { id: '1F', image: '1f.jpg', minZ: 0, maxZ: 10 },
    ]
    expect(selectFloor(floors, 5).id).toBe('1F')
    expect(selectFloor(floors, -5).id).toBe('B')
  })

  it('falls back to the first floor when z is null/undefined', () => {
    const floors = [
      { id: 'B', image: 'b.jpg', minZ: -10, maxZ: 0 },
      { id: '1F', image: '1f.jpg', minZ: 0, maxZ: 10 },
    ]
    expect(selectFloor(floors, null).id).toBe('B')
    expect(selectFloor(floors, undefined).id).toBe('B')
  })
})
