import border1F from '../../resources/maps/border/r6-maps-border-blueprint-1.jpg'

// Rotation/scale/offset ported verbatim from r6-rec-parser's
// tools/research/ground_truth/border/calibration.json -- explicitly logged there as
// low-confidence (single match, coarse grid search). A starting point to refine visually
// (Task 11's manual verification), not a finished transform.
//
// Single floor for v1: Border has three blueprint images (all 1600x900, same framing), and
// they all share this ONE transform -- Ubisoft frames every floor of a map identically, only
// the floor artwork differs. But the z-ranges that would trigger switching between floors
// haven't been measured (that requires watching known stairwell crossings in the in-game
// replay viewer, the same manual process the rotation/scale calibration itself used -- not
// something derivable from the trace data alone). A wide-open [-Infinity, Infinity] range
// means every player always resolves to 1F for now; adding real floor-follow later is just
// adding more entries here with measured minZ/maxZ, no code changes required.
const BORDER_CALIBRATION = {
  rotationDeg: 90,
  scale: 10.0,
  offsetX: -50.69502639770508,
  offsetY: -447.9841499328613,
  floors: [{ id: '1F', image: border1F, minZ: -Infinity, maxZ: Infinity }],
}

const MAP_CALIBRATIONS = { Border: BORDER_CALIBRATION }

export function getMapCalibration(mapName) {
  return MAP_CALIBRATIONS[mapName] ?? null
}

export function worldToMapPixel(x, y, calibration) {
  const rad = (calibration.rotationDeg * Math.PI) / 180
  const rotatedX = x * Math.cos(rad) - y * Math.sin(rad)
  const rotatedY = x * Math.sin(rad) + y * Math.cos(rad)
  return {
    px: rotatedX * calibration.scale + calibration.offsetX,
    py: rotatedY * calibration.scale + calibration.offsetY,
  }
}
