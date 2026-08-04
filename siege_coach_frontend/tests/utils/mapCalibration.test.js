import { describe, it, expect } from 'vitest'
import { getMapCalibration, worldToMapPixel } from '../../src/utils/mapCalibration.js'

describe('getMapCalibration', () => {
  it('returns Border\'s calibration', () => {
    const calib = getMapCalibration('Border')
    expect(calib).not.toBeNull()
    expect(calib.floors.length).toBeGreaterThan(0)
  })

  it('returns null for an uncalibrated map', () => {
    expect(getMapCalibration('Chalet')).toBeNull()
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
})
