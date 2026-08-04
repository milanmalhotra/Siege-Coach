// src/weaponIcons.js
import { preloadImages } from './preloadImages.js'
import { normalizeIconName, globToBasenameMap } from './iconNames.js'

const ICONS = globToBasenameMap(
  import.meta.glob('../../resources/weapons/*.svg', { eager: true, query: '?url', import: 'default' }),
)

preloadImages(Object.values(ICONS))

// Returns null on any miss -- an unrecognized/future weapon name, or missing input. Callers
// render text-only on null, never a broken image, matching operatorIconUrl's contract.
export function weaponIconUrl(weaponName) {
  if (!weaponName) return null
  return ICONS[normalizeIconName(weaponName)] ?? null
}
