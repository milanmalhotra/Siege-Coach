import { describe, it, expect } from 'vitest'
import { getMapCalibration, worldToMapPixel, calibrateYawDeg } from '../../src/utils/mapCalibration.js'
import { selectFloor } from '../../src/utils/replayFloors.js'

describe('getMapCalibration', () => {
  it('returns Border\'s calibration', () => {
    const calib = getMapCalibration('Border')
    expect(calib).not.toBeNull()
    expect(calib.floors.length).toBeGreaterThan(0)
    expect(calib.coneCalibration).toEqual({ mirror: true, offsetDeg: -7 })
  })

  it('returns null for an uncalibrated map', () => {
    expect(getMapCalibration('Consulate')).toBeNull()
  })

  it('returns Chalet\'s confirmed calibration', () => {
    const calib = getMapCalibration('Chalet')
    expect(calib).not.toBeNull()
    expect(calib.floors.map((f) => f.id)).toEqual(['Basement', '1F', '2F'])
    expect(calib.coneCalibration).toEqual({ mirror: true, offsetDeg: -7 })
  })

  it('resolves Border\'s confirmed 1F/2F z-boundary (z>=3.0 is 2F, z<=2.9 is 1F)', () => {
    const { floors } = getMapCalibration('Border')
    expect(selectFloor(floors, 2.9).id).toBe('1F')
    expect(selectFloor(floors, 3.0).id).toBe('2F')
  })

  it('resolves Chalet\'s confirmed floor z-boundaries', () => {
    const { floors } = getMapCalibration('Chalet')
    expect(selectFloor(floors, -1.95).id).toBe('Basement')
    expect(selectFloor(floors, -1.85).id).toBe('1F')
    expect(selectFloor(floors, 1.65).id).toBe('1F')
    expect(selectFloor(floors, 1.75).id).toBe('2F')
  })
})

describe('worldToMapPixel', () => {
  it('applies rotation, scale, and offset', () => {
    const calib = { rotationDeg: 0, scale: 10, offsetX: 5, offsetY: -5 }
    const { px, py } = worldToMapPixel(1, 2, calib)
    expect(px).toBeCloseTo(1 * 10 + 5)
    expect(py).toBeCloseTo(2 * 10 - 5)
  })

  it('applies a 90 degree rotation', () => {
    const calib = { rotationDeg: 90, scale: 1, offsetX: 0, offsetY: 0 }
    const { px, py } = worldToMapPixel(1, 0, calib)
    expect(px).toBeCloseTo(0, 5)
    expect(py).toBeCloseTo(1, 5)
  })

  it('flips the rotated X axis when mirror is set', () => {
    const calib = { rotationDeg: 0, scale: 10, offsetX: 0, offsetY: 0, mirror: true }
    const { px, py } = worldToMapPixel(1, 2, calib)
    expect(px).toBeCloseTo(-10)
    expect(py).toBeCloseTo(20)
  })

  it('does not mirror by default when the flag is absent', () => {
    const calib = { rotationDeg: 0, scale: 10, offsetX: 0, offsetY: 0 }
    const { px } = worldToMapPixel(1, 2, calib)
    expect(px).toBeCloseTo(10)
  })
})

describe('calibrateYawDeg', () => {
  it('flips and adds the offset when mirror is set', () => {
    // Matches r6-rec-parser's own validated finding for Border: flip + 92 degree offset.
    expect(calibrateYawDeg(0, { mirror: true, offsetDeg: 92 })).toBeCloseTo(92)
    expect(calibrateYawDeg(10, { mirror: true, offsetDeg: 92 })).toBeCloseTo(82)
  })

  it('adds the offset without flipping when mirror is false', () => {
    expect(calibrateYawDeg(10, { mirror: false, offsetDeg: 92 })).toBeCloseTo(102)
  })
})
