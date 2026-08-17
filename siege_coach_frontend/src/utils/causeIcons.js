// src/utils/causeIcons.js
// Resolves a kill's CAUSE -- the weapon, gadget, unique ability or melee that caused it, per
// r6-rec-parser's per-kill `cause` -- to an icon URL. This supersedes calling weaponIconUrl()
// directly for kill-feed lines: a cause is a weapon only about four times in five.
import { preloadImages } from './preloadImages.js'
import { normalizeIconName, globToBasenameMap } from './iconNames.js'
import { weaponIconUrl, __weaponIcons } from './weaponIcons.js'
import meleeIcon from '../../resources/misc/melee.svg?url'

// Gadgets and unique abilities share one directory and one namespace on purpose -- see
// db/load_operator_gadgets.py. The parser makes no distinction between them either.
const GADGET_ICONS = globToBasenameMap(
  import.meta.glob('../../resources/gadgets/*.png', { eager: true, query: '?url', import: 'default' }),
)

// weaponIcons.js already preloads its own set.
preloadImages([...Object.values(GADGET_ICONS), meleeIcon])

// recparser sometimes uses an internal name ubisoft.com spells differently. Only entries
// verified against real kill data belong here -- an unrecognized cause must render no icon
// rather than a plausible wrong one.
//
//   GU MINE       ubisoft.com lists Lesion's ability as bare "GU".
//   QUILL GRENADE Thorn's Razorbloom Shell, her only lethal gadget.
const CAUSE_ALIASES = {
  gumine: 'gu',
  quillgrenade: 'razorbloomshell',
}

// No ubisoft.com source exists for melee, so resources/misc/melee.svg is hand-authored.
const MELEE = 'melee'

/**
 * The icon for a kill cause, or null when nothing matches.
 *
 * Weapons are searched before gadgets; causeIcons.test.js verifies the two sets are disjoint,
 * which is what makes that order safe. Callers render text-only on null, never a broken image,
 * matching operatorIconUrl's and weaponIconUrl's contract.
 */
export function causeIconUrl(causeName) {
  if (!causeName) return null
  const key = normalizeIconName(causeName)
  if (key === MELEE) return meleeIcon
  const aliased = CAUSE_ALIASES[key] ?? key
  return weaponIconUrl(aliased) ?? GADGET_ICONS[aliased] ?? null
}

// Exported for the disjointness test, which is what lets causeIconUrl pick an order at all.
export const __iconSets = { WEAPON_ICONS: __weaponIcons, GADGET_ICONS, CAUSE_ALIASES, meleeIcon }
