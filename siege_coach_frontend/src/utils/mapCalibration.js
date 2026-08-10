import border1F from '../../resources/maps/border/r6-maps-border-blueprint-1.jpg'
import border2F from '../../resources/maps/border/r6-maps-border-blueprint-2.jpg'
import chaletBasement from '../../resources/maps/chalet/r6-maps-chalet-blueprint-1.jpg'
import chalet1F from '../../resources/maps/chalet/r6-maps-chalet-blueprint-2.jpg'
import chalet2F from '../../resources/maps/chalet/r6-maps-chalet-blueprint-3.jpg'

// Rotation/scale/offset/mirror visually confirmed against real gameplay (2026-08-04) using
// the in-app calibration panel (ReplayCalibrationPanel.jsx) -- superseding the original
// low-confidence values ported from r6-rec-parser's own research folder (single match,
// coarse grid search). This is now a verified transform, not a starting point.
//
// Both floors share this ONE transform -- Ubisoft frames every floor of a map identically,
// only the floor artwork differs. z-boundary between 1F and 2F confirmed by manual
// observation against a real replay (2026-08-04): z >= 3.0 is 2F, z <= 2.9 is 1F. Border's
// third blueprint image (r6-maps-border-blueprint-3.jpg) is the rooftop, not a third
// walkable floor with its own room layout -- its z-threshold isn't measured yet, so roof
// players currently still resolve to 2F (the last real floor band) until that threshold is
// added as one more entry below.
const BORDER_CALIBRATION = {
  rotationDeg: 180,
  scale: 16,
  offsetX: -658.695026397705,
  offsetY: -836.984149932861,
  mirror: true,
  // Yaw's raw quaternion has a different zero/sign convention than the position axes, and
  // the mismatch is corrected independently of whatever rotation/mirror the position
  // transform above uses. r6-rec-parser's own research (docs/research/phase-3-findings.md)
  // found flip + a +92 degree offset for Border 2F under a nearly-identical position
  // transform -- a validated starting point that got refined live via
  // ReplayCalibrationPanel.jsx to these exact values, confirmed against real gameplay
  // (2026-08-04).
  coneCalibration: { mirror: true, offsetDeg: -7 },
  floors: [
    { id: '1F', image: border1F, minZ: -Infinity, maxZ: 3.0 },
    { id: '2F', image: border2F, minZ: 3.0, maxZ: Infinity },
  ],
}

// Rotation/scale/mirror/cone calibration visually confirmed against real gameplay
// (2026-08-10) using the in-app calibration panel (ReplayCalibrationPanel.jsx), against
// match 0d44f2a9-0eb4-4807-9a59-7e7fa59b69a7 -- all four happened to match the Border-seeded
// starting guess exactly, so only offsetX/offsetY (map-origin dependent, no reason to
// inherit Border's) needed live tuning. Cone calibration confirmed the same session,
// independently of the position transform (see calibrateYawDeg's own comment for why).
// Basement/1F/2F z-boundaries confirmed by manual observation of staircase crossings in the
// same match, using a per-player z label added to the map for this purpose: Basement at
// z <= -1.9, 1F from -1.8 to 1.7, 2F from 1.8 to 7 (roof entry observed starting at 7.1+) --
// the boundaries below are the midpoints of those observed gaps. Chalet's 4th blueprint
// image (roof) is a mostly-solid exterior shot, not a real floor plan -- its z-boundary
// isn't measured, so a player who somehow reaches it currently still resolves to 2F (the
// last real floor band), same call Border made for its own unused roof image.
const CHALET_CALIBRATION = {
  rotationDeg: 180,
  scale: 16,
  offsetX: 817,
  offsetY: 401.5,
  mirror: true,
  coneCalibration: { mirror: true, offsetDeg: -7 },
  floors: [
    { id: 'Basement', image: chaletBasement, minZ: -Infinity, maxZ: -1.85 },
    { id: '1F', image: chalet1F, minZ: -1.85, maxZ: 1.75 },
    { id: '2F', image: chalet2F, minZ: 1.75, maxZ: Infinity },
  ],
}

const MAP_CALIBRATIONS = { Border: BORDER_CALIBRATION, Chalet: CHALET_CALIBRATION }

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

// Cone calibration is intentionally decoupled from the position transform above (its own
// mirror + a fixed additive offset, not the position's rotationDeg/mirror) -- the raw yaw
// quaternion's zero/sign convention doesn't line up with the position axes, and the
// mismatch has to be corrected independently. Stays in DEGREES throughout (matching
// r6-rec-parser's own yaw units) -- converting to radians before combining with the offset
// was the exact units bug that made real few-degree turns render as multi-hundred-degree
// spins in r6-rec-parser's own visualization research.
export function calibrateYawDeg(yawDeg, coneCalibration) {
  const flipped = coneCalibration.mirror ? -yawDeg : yawDeg
  return flipped + coneCalibration.offsetDeg
}
