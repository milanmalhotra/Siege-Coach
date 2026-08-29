import { describe, it, expect } from 'vitest'
import {
  MASK_BREAKABLE, MASK_OPEN, MASK_SOLID,
  classifyMaskPixel, classifyVisibility, segmentCrossings,
} from '../../src/utils/lineOfSight.js'

// A 10x10 mask with a vertical solid wall at x=4 and a vertical breakable wall at x=7.
function maskWithWalls() {
  const w = 10
  const h = 10
  const data = new Uint8Array(w * h).fill(MASK_OPEN)
  for (let y = 0; y < h; y++) {
    data[y * w + 4] = MASK_SOLID
    data[y * w + 7] = MASK_BREAKABLE
  }
  return { width: w, height: h, data }
}

describe('classifyMaskPixel', () => {
  it('reads the blueprint white wall stroke as solid', () => {
    expect(classifyMaskPixel(255, 255, 255)).toBe(MASK_SOLID)
    expect(classifyMaskPixel(242, 244, 241)).toBe(MASK_SOLID)
  })

  it('reads the breakable-wall yellow as breakable', () => {
    expect(classifyMaskPixel(214, 176, 44)).toBe(MASK_BREAKABLE)
  })

  it('does not read the snowy exterior as wall', () => {
    // Verified against the real Chalet blueprint: snow is lighter but tinted, so it fails
    // the low-saturation test that the pure-white wall stroke passes.
    expect(classifyMaskPixel(226, 214, 205)).toBe(MASK_OPEN)
    expect(classifyMaskPixel(198, 190, 188)).toBe(MASK_OPEN)
  })

  it('does not read dark interior floor as wall', () => {
    expect(classifyMaskPixel(60, 40, 35)).toBe(MASK_OPEN)
  })
})

describe('segmentCrossings', () => {
  it('finds no crossing for a segment that clears both walls', () => {
    const m = maskWithWalls()
    expect(segmentCrossings(0, 1, 3, 1, m)).toEqual({ solid: 0, breakable: 0 })
  })

  it('counts a solid wall the segment passes through', () => {
    const m = maskWithWalls()
    expect(segmentCrossings(0, 5, 6, 5, m)).toEqual({ solid: 1, breakable: 0 })
  })

  it('counts a breakable wall separately from a solid one', () => {
    const m = maskWithWalls()
    expect(segmentCrossings(0, 5, 9, 5, m)).toEqual({ solid: 1, breakable: 1 })
  })

  it('counts a thick wall as one crossing, not one per pixel', () => {
    // Blueprint wall strokes are ~8px wide; a run must not read as 8 walls.
    const w = 20, h = 3
    const data = new Uint8Array(w * h).fill(MASK_OPEN)
    for (let y = 0; y < h; y++) for (let x = 6; x < 14; x++) data[y * w + x] = MASK_SOLID
    expect(segmentCrossings(0, 1, 19, 1, { width: w, height: h, data }).solid).toBe(1)
  })

  it('treats a segment leaving the mask bounds as uncounted rather than throwing', () => {
    const m = maskWithWalls()
    expect(() => segmentCrossings(-5, 5, 50, 5, m)).not.toThrow()
  })
})

describe('classifyVisibility', () => {
  const occluded = { solid: 2, breakable: 0 }

  it('keeps a target the focal player hit solid even through a wall', () => {
    expect(classifyVisibility({
      hitByFocal: true, isEngagementVictim: false, calibrated: true, sameFloor: true,
      crossings: occluded,
    })).toBe('visible')
  })

  it('keeps the engagement victim solid even through a wall', () => {
    // The kill is proof a bullet reached them; a soft wall does not make it untrue.
    expect(classifyVisibility({
      hitByFocal: false, isEngagementVictim: true, calibrated: true, sameFloor: true,
      crossings: occluded,
    })).toBe('visible')
  })

  it('reports uncertain on a map with no calibration', () => {
    expect(classifyVisibility({
      hitByFocal: false, isEngagementVictim: false, calibrated: false, sameFloor: true,
      crossings: null,
    })).toBe('uncertain')
  })

  it('reports uncertain across floors', () => {
    expect(classifyVisibility({
      hitByFocal: false, isEngagementVictim: false, calibrated: true, sameFloor: false,
      crossings: { solid: 0, breakable: 0 },
    })).toBe('uncertain')
  })

  it('reports occluded behind a solid wall', () => {
    expect(classifyVisibility({
      hitByFocal: false, isEngagementVictim: false, calibrated: true, sameFloor: true,
      crossings: occluded,
    })).toBe('occluded')
  })

  it('reports uncertain behind only a breakable wall, which may have been blown open', () => {
    expect(classifyVisibility({
      hitByFocal: false, isEngagementVictim: false, calibrated: true, sameFloor: true,
      crossings: { solid: 0, breakable: 1 },
    })).toBe('uncertain')
  })

  it('reports visible with nothing in between', () => {
    expect(classifyVisibility({
      hitByFocal: false, isEngagementVictim: false, calibrated: true, sameFloor: true,
      crossings: { solid: 0, breakable: 0 },
    })).toBe('visible')
  })
})
