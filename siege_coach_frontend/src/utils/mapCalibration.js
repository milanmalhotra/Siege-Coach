import border1F from '../../resources/maps/border/r6-maps-border-blueprint-1.jpg'
import border2F from '../../resources/maps/border/r6-maps-border-blueprint-2.jpg'

// Rotation/scale/offset ported verbatim from r6-rec-parser's
// tools/research/ground_truth/border/calibration.json -- explicitly logged there as
// low-confidence (single match, coarse grid search). A starting point to refine visually,
// not a finished transform.
//
// Both floors share this ONE transform -- Ubisoft frames every floor of a map identically,
// only the floor artwork differs. z-boundary between 1F and 2F confirmed by manual
// observation against a real replay (2026-08-04): z >= 3.0 is 2F, z <= 2.9 is 1F. Border's
// third blueprint image (r6-maps-border-blueprint-3.jpg) is the rooftop, not a third
// walkable floor with its own room layout -- its z-threshold isn't measured yet, so roof
// players currently still resolve to 2F (the last real floor band) until that threshold is
// added as one more entry below.
const BORDER_CALIBRATION = {
  rotationDeg: 90,
  scale: 10.0,
  offsetX: -50.69502639770508,
  offsetY: -447.9841499328613,
  mirror: false,
  floors: [
    { id: '1F', image: border1F, minZ: -Infinity, maxZ: 3.0 },
    { id: '2F', image: border2F, minZ: 3.0, maxZ: Infinity },
  ],
}

const MAP_CALIBRATIONS = { Border: BORDER_CALIBRATION }

export function getMapCalibration(mapName) {
  return MAP_CALIBRATIONS[mapName] ?? null
}

// Mirror flips the rotated X axis (left-right) before scale/offset -- applied post-rotation
// so it composes cleanly with any rotation angle, matching the original POC calibration
// tool's rotation+mirror control pair.
export function worldToMapPixel(x, y, calibration) {
  const rad = (calibration.rotationDeg * Math.PI) / 180
  let rotatedX = x * Math.cos(rad) - y * Math.sin(rad)
  const rotatedY = x * Math.sin(rad) + y * Math.cos(rad)
  if (calibration.mirror) rotatedX = -rotatedX
  return {
    px: rotatedX * calibration.scale + calibration.offsetX,
    py: rotatedY * calibration.scale + calibration.offsetY,
  }
}
