import { getMapCalibration, worldToMapPixel } from './mapCalibration.js'

// Line-of-sight for the first-person panel, read off the official per-floor blueprints we
// already ship and already calibrate. Ubisoft's own legend does the classification for us:
// solid walls are drawn as white strokes, breakable walls as yellow dashes.
//
// Blueprints show the PRISTINE map, so a wall blown open mid-round still reads as solid here.
// That is why evidence from the round itself outranks this: see classifyVisibility().

export const MASK_OPEN = 0
export const MASK_SOLID = 1
export const MASK_BREAKABLE = 2

// Thresholds measured against the real Chalet blueprint: wall strokes are near-pure white and
// almost unsaturated, while the snowy exterior is lighter than the interior but always tinted,
// so saturation is what separates them, not brightness.
export function classifyMaskPixel(r, g, b) {
  const mx = Math.max(r, g, b)
  const mn = Math.min(r, g, b)
  if (r > 235 && g > 235 && b > 235 && mx - mn < 14) return MASK_SOLID
  if (r > 150 && g > 120 && b < 90 && r - b > 70) return MASK_BREAKABLE
  return MASK_OPEN
}

// Walls are ~8px strokes, so this counts RUNS entered, not pixels touched: passing through one
// wall is one crossing. Pixels outside the mask count as open rather than throwing, which keeps
// a target standing off the edge of a blueprint from reading as walled in.
export function segmentCrossings(x0, y0, x1, y1, mask) {
  const { width, height, data } = mask
  const dx = x1 - x0
  const dy = y1 - y0
  const steps = Math.max(1, Math.ceil(Math.max(Math.abs(dx), Math.abs(dy))))
  let solid = 0
  let breakable = 0
  let prev = MASK_OPEN
  for (let i = 0; i <= steps; i++) {
    const t = i / steps
    const px = Math.round(x0 + dx * t)
    const py = Math.round(y0 + dy * t)
    let cur = MASK_OPEN
    if (px >= 0 && px < width && py >= 0 && py < height) cur = data[py * width + px]
    if (cur !== prev) {
      if (cur === MASK_SOLID) solid += 1
      else if (cur === MASK_BREAKABLE) breakable += 1
    }
    prev = cur
  }
  return { solid, breakable }
}

// Evidence from the round outranks blueprint geometry, always. A bullet that reached a player
// proves the line existed, whatever the pristine blueprint says about the wall it went through.
export function classifyVisibility({
  hitByFocal, isEngagementVictim, calibrated, sameFloor, crossings,
}) {
  if (hitByFocal || isEngagementVictim) return 'visible'
  if (!calibrated || !sameFloor || !crossings) return 'uncertain'
  if (crossings.solid > 0) return 'occluded'
  if (crossings.breakable > 0) return 'uncertain'
  return 'visible'
}

// --- blueprint rasterization -------------------------------------------------------------
// Masks are built once per map+floor and cached. Until one resolves, callers get null and
// every target falls to 'uncertain' rather than to a guess.

const masks = new Map()
const pending = new Set()
const maskListeners = new Set()

// A mask arrives one image-load after the first render that wanted it. Nothing else would
// re-render a paused panel, so it would sit on 'uncertain' until the user scrubbed.
export function onMaskLoaded(cb) {
  maskListeners.add(cb)
  return () => maskListeners.delete(cb)
}

function maskFromImage(img) {
  const canvas = document.createElement('canvas')
  canvas.width = img.naturalWidth
  canvas.height = img.naturalHeight
  const ctx = canvas.getContext('2d', { willReadFrequently: true })
  ctx.drawImage(img, 0, 0)
  const { data: rgba } = ctx.getImageData(0, 0, canvas.width, canvas.height)
  const data = new Uint8Array(canvas.width * canvas.height)
  for (let i = 0, p = 0; i < rgba.length; i += 4, p += 1) {
    data[p] = classifyMaskPixel(rgba[i], rgba[i + 1], rgba[i + 2])
  }
  return { width: canvas.width, height: canvas.height, data }
}

export function maskFor(mapName, floor) {
  if (!mapName || !floor) return null
  const key = `${mapName}:${floor.id}`
  if (masks.has(key)) return masks.get(key)
  if (!pending.has(key)) {
    pending.add(key)
    const img = new Image()
    const settle = (value) => {
      masks.set(key, value)
      pending.delete(key)
      maskListeners.forEach((cb) => cb())
    }
    img.onload = () => settle(maskFromImage(img))
    img.onerror = () => settle(null)
    img.src = floor.image
  }
  return null
}

export function floorFor(calibration, z) {
  if (!calibration) return null
  return calibration.floors.find((f) => z >= f.minZ && z < f.maxZ) ?? null
}

// Crossings are cached on quantized world cells. The panel runs off an animation frame, but a
// player does not leave a 0.25m cell every frame, so this collapses to a lookup during normal
// playback and keeps the DDA off the hot path.
const CELL_M = 0.25
const crossingCache = new Map()

export function worldCrossings(from, to, mapName, calibration, mask) {
  if (!mask || !calibration) return null
  const key = `${mapName}|${Math.round(from.x / CELL_M)},${Math.round(from.y / CELL_M)}|`
    + `${Math.round(to.x / CELL_M)},${Math.round(to.y / CELL_M)}|${mask.width}`
  const hit = crossingCache.get(key)
  if (hit) return hit
  const a = worldToMapPixel(from.x, from.y, calibration)
  const b = worldToMapPixel(to.x, to.y, calibration)
  const out = segmentCrossings(a.px, a.py, b.px, b.py, mask)
  if (crossingCache.size > 20000) crossingCache.clear()
  crossingCache.set(key, out)
  return out
}

export function calibrationFor(mapName) {
  return getMapCalibration(mapName)
}
