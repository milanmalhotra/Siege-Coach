// src/operatorIcons.js
import { preloadImages } from './preloadImages.js'
import { normalizeIconName, globToBasenameMap } from './iconNames.js'

const ICONS = globToBasenameMap(
  import.meta.glob('../../resources/operators/*.svg', { eager: true, query: '?url', import: 'default' }),
)

preloadImages(Object.values(ICONS))

// Returns null on any miss -- covers generic "Recruit" (only 5 color-variant files exist,
// side/color isn't derivable from the operator name alone) and any future un-vendored
// operator. Callers render text-only on null, never a broken image.
export function operatorIconUrl(operatorName) {
  if (!operatorName) return null
  return ICONS[normalizeIconName(operatorName)] ?? null
}
