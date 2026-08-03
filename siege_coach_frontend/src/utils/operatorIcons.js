// src/operatorIcons.js
import { preloadImages } from './preloadImages.js'

// ø (U+00F8) has no canonical Unicode decomposition -- unlike á/ã/ä, NFD normalization does
// not split it into "o" + a combining mark, so it needs an explicit pre-replacement or
// "Nøkk" would normalize to "nkk" instead of "nokk" (verified against the vendored SVG set).
const SPECIAL_CHARS = { 'ø': 'o', 'Ø': 'O' }

// \p{Mn} is the Unicode "Mark, nonspacing" category -- exactly the combining accent marks
// NFD normalization splits off (e.g. the acute accent from "a" + combining-acute -> "a").
// A Unicode property escape, not a hardcoded character range, so nothing here needs a raw
// combining character typed into the source file.
const COMBINING_MARKS = /\p{Mn}/gu

function normalize(name) {
  let s = name
  for (const [from, to] of Object.entries(SPECIAL_CHARS)) s = s.split(from).join(to)
  return s.normalize('NFD').replace(COMBINING_MARKS, '').toLowerCase().replace(/[^a-z0-9]/g, '')
}

function globToBasenameMap(glob) {
  const map = {}
  for (const [path, url] of Object.entries(glob)) {
    map[path.split('/').pop().replace(/\.svg$/, '')] = url
  }
  return map
}

const ICONS = globToBasenameMap(
  import.meta.glob('../../resources/operators/*.svg', { eager: true, query: '?url', import: 'default' }),
)

preloadImages(Object.values(ICONS))

// Returns null on any miss -- covers generic "Recruit" (only 5 color-variant files exist,
// side/color isn't derivable from the operator name alone) and any future un-vendored
// operator. Callers render text-only on null, never a broken image.
export function operatorIconUrl(operatorName) {
  if (!operatorName) return null
  return ICONS[normalize(operatorName)] ?? null
}
