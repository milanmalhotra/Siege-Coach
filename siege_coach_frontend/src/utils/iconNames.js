// src/utils/iconNames.js
// Shared by operatorIcons.js and weaponIcons.js: both vendor SVGs keyed by a
// fully-stripped-alphanumeric lowercase basename, so both need identical normalization to
// match a display name (e.g. "R4-C", "Tubarão") to its file.

// ø (U+00F8) has no canonical Unicode decomposition -- unlike á/ã/ä, NFD normalization does
// not split it into "o" + a combining mark, so it needs an explicit pre-replacement or
// "Nøkk" would normalize to "nkk" instead of "nokk" (verified against the vendored SVG set).
const SPECIAL_CHARS = { 'ø': 'o', 'Ø': 'O' }

// \p{Mn} is the Unicode "Mark, nonspacing" category -- exactly the combining accent marks
// NFD normalization splits off (e.g. the acute accent from "a" + combining-acute -> "a").
const COMBINING_MARKS = /\p{Mn}/gu

export function normalizeIconName(name) {
  let s = name
  for (const [from, to] of Object.entries(SPECIAL_CHARS)) s = s.split(from).join(to)
  return s.normalize('NFD').replace(COMBINING_MARKS, '').toLowerCase().replace(/[^a-z0-9]/g, '')
}

// Strips whatever extension the file has, not just .svg -- the gadget set scraped from
// ubisoft.com is PNG while the weapon and operator sets are SVG, and both have to key on the
// bare basename for normalizeIconName to match against.
export function globToBasenameMap(glob) {
  const map = {}
  for (const [path, url] of Object.entries(glob)) {
    map[path.split('/').pop().replace(/\.[^.]+$/, '')] = url
  }
  return map
}
