import { worldToMapPixel, calibrateYawDeg } from './mapCalibration.js'
import { frameAtElapsed } from './replayPlayback.js'

export const SHOT_LINE_LIFETIME_S = 0.25
export const HIT_FLASH_S = 0.3
export const CLIP_PADDING_M = 6
export const CLIP_DEFAULT_SPEED = 0.5
const VIEWPORT_W = 1600
const VIEWPORT_ASPECT = VIEWPORT_W / 900
// Floor on the crop width, capping the zoom at 3x. The tokens and cones are sized in map
// pixels, so they magnify with the crop. Without this, a point-blank fight would fill the
// viewport with two operator icons and no readable map.
const MIN_CLIP_W_PX = VIEWPORT_W / 3
// How finely the clip window is sampled to build the auto-crop bounding box; a viewport
// crop does not need frame-accurate precision the way on-screen aim does.
const BOUNDS_SAMPLE_STEP_S = 0.2

export function clampElapsed(t, clip) {
  return Math.min(clip.end_t, Math.max(clip.start_t, t))
}

// Restarting a finished clip: Play at or past the end rewinds instead of doing nothing.
export function playFrom(elapsedS, clip) {
  if (!clip) return elapsedS
  return elapsedS >= clip.end_t ? clip.start_t : elapsedS
}

// A shot line belongs to its shooter, so it takes that player's side color and dimming.
// hit is true/false/null: null means the parser could not link the bullet either way.
export function shotClassNames(sideSuffix, dimmed, hit = null) {
  return [
    'replay-shot-line',
    `replay-shot-line-${sideSuffix}`,
    dimmed ? 'replay-token-dimmed' : '',
    hit === true ? 'replay-shot-line-hit' : '',
  ].filter(Boolean).join(' ')
}

export function activeShots(shots, elapsedS) {
  if (!shots?.length) return []
  return shots.filter((s) => s.t <= elapsedS && s.t > elapsedS - SHOT_LINE_LIFETIME_S)
}

// Every landed shot still flashing, across all shooters, keyed by who it hit. Shots with no
// target have nobody to flash, so they are skipped.
export function activeHits(players, elapsedS) {
  const out = []
  for (const p of players ?? []) {
    for (const s of p.shots ?? []) {
      if (s.hit === true && s.target?.player && s.t <= elapsedS && s.t > elapsedS - HIT_FLASH_S) {
        out.push({ target: s.target.player, t: s.t })
      }
    }
  }
  return out
}

// Victim first, so it wins when the focal player is following neither of the two. Deduped by
// lowercase username: a self-kill names the same player as both victim and killer, which would
// otherwise produce a no-op Swap button. Only players the round captured frames for qualify.
// A kill can name a player with no positions at all.
export function fpvCandidatesFor(engagement, players) {
  if (!engagement) return []
  const seen = new Set()
  const out = []
  for (const name of [engagement.victim, engagement.killer]) {
    if (!name) continue
    const key = name.toLowerCase()
    if (seen.has(key)) continue
    if (!players?.some((p) => p.username.toLowerCase() === key)) continue
    seen.add(key)
    out.push(name)
  }
  return out
}

// linked is a lower bound: the ray channel misses some bullets, so an unlinked hit is not a miss.
export function hitLinkLine(hitLink) {
  if (!hitLink) return 'Hit data not available for this round'
  const { linked, hits_total: hitsTotal, pct } = hitLink
  return `${linked} of ${hitsTotal} hits in this round linked to a bullet (${pct}%)`
}

// Pixels per meter from the calibration itself, so a rotated or scaled map still measures right.
function pxPerMeter(calibration) {
  const a = worldToMapPixel(0, 0, calibration)
  const b = worldToMapPixel(1, 0, calibration)
  return Math.hypot(b.px - a.px, b.py - a.py)
}

export function paddingPx(calibration) {
  return CLIP_PADDING_M * pxPerMeter(calibration)
}

export function shotLine(shot, calibration, maxLenPx) {
  const { px, py } = worldToMapPixel(shot.x, shot.y, calibration)
  const lenPx = shot.range_m == null
    ? maxLenPx
    : Math.min(maxLenPx, shot.range_m * pxPerMeter(calibration))
  const yawRad = (calibrateYawDeg(shot.yaw, calibration.coneCalibration) * Math.PI) / 180
  // Same screen convention as conePath: yaw 0 points up, increasing clockwise.
  return { x1: px, y1: py, x2: px + lenPx * Math.sin(yawRad), y2: py - lenPx * Math.cos(yawRad) }
}

// Bounding box, in viewport pixels, of the two players' positions across the clip window,
// padded and grown to the viewport's aspect so the crop never distorts the map.
export function clipBounds(players, engagement, calibration, padPx) {
  const names = [engagement.killer, engagement.victim]
    .filter(Boolean)
    .map((n) => String(n).toLowerCase())
  const xs = []
  const ys = []
  for (const p of players) {
    if (!names.includes(String(p.username ?? '').toLowerCase())) continue
    for (
      let t = engagement.clip.start_t;
      t <= engagement.clip.end_t + 1e-9;
      t += BOUNDS_SAMPLE_STEP_S
    ) {
      const f = frameAtElapsed(p.frames, t)
      if (!f) continue
      const { px, py } = worldToMapPixel(f.x, f.y, calibration)
      xs.push(px)
      ys.push(py)
    }
  }
  if (!xs.length) return { x: 0, y: 0, w: VIEWPORT_W, h: 900 }
  let x = Math.min(...xs) - padPx
  let y = Math.min(...ys) - padPx
  let w = Math.max(...xs) - Math.min(...xs) + 2 * padPx
  let h = Math.max(...ys) - Math.min(...ys) + 2 * padPx
  if (w < MIN_CLIP_W_PX) {
    x -= (MIN_CLIP_W_PX - w) / 2
    w = MIN_CLIP_W_PX
  }
  if (w / h > VIEWPORT_ASPECT) {
    const grown = w / VIEWPORT_ASPECT
    y -= (grown - h) / 2
    h = grown
  } else {
    const grown = h * VIEWPORT_ASPECT
    x -= (grown - w) / 2
    w = grown
  }
  return { x, y, w, h }
}
