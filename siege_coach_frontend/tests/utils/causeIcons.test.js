import { describe, it, expect } from 'vitest'
import { causeIconUrl, __iconSets } from '../../src/utils/causeIcons.js'

describe('causeIconUrl', () => {
  it('resolves a primary weapon cause', () => {
    expect(causeIconUrl('R4-C')).toMatch(/r4c\.svg/)
  })

  it('resolves a secondary weapon cause', () => {
    // The whole point of the feature: an SMG-11 kill by a Smoke carrying an M590A1 must show
    // the SMG-11, not the shotgun. 110 of 1069 local kills are this case.
    expect(causeIconUrl('SMG-11')).toMatch(/smg11\.svg/)
    expect(causeIconUrl('M45 MEUSOC')).toMatch(/m45meusoc\.svg/)
  })

  it('resolves a secondary-gadget cause', () => {
    expect(causeIconUrl('NITRO CELL')).toMatch(/nitrocell\.png/)
    expect(causeIconUrl('FRAG GRENADE')).toMatch(/fraggrenade\.png/)
  })

  it('resolves a unique-ability cause', () => {
    expect(causeIconUrl('ENTRY DENIAL DEVICE')).toMatch(/entrydenialdevice\.png/)
  })

  it('resolves melee to the hand-authored icon', () => {
    expect(causeIconUrl('MELEE')).toMatch(/melee\.svg/)
  })

  it('applies the verified aliases where recparser and ubisoft.com disagree', () => {
    // recparser says GU MINE; ubisoft.com lists Lesion's ability as bare "GU".
    expect(causeIconUrl('GU MINE')).toMatch(/gu\.png/)
    // recparser says QUILL GRENADE; ubisoft.com calls Thorn's shell RAZORBLOOM SHELL.
    expect(causeIconUrl('QUILL GRENADE')).toMatch(/razorbloomshell\.png/)
  })

  it('normalizes case, spaces, punctuation and accents', () => {
    expect(causeIconUrl('nitro cell')).toMatch(/nitrocell\.png/)
    // recparser spells this ASCII; ubisoft.com ships it accented, and the scraper decomposes
    // the accent so both spellings land on the same file.
    expect(causeIconUrl('KONA STATION')).toMatch(/konastation\.png/)
    expect(causeIconUrl('KÓNA STATION')).toMatch(/konastation\.png/)
  })

  it('returns null rather than a wrong icon for an unknown or missing cause', () => {
    expect(causeIconUrl('Some Future Gadget')).toBeNull()
    expect(causeIconUrl(undefined)).toBeNull()
    expect(causeIconUrl(null)).toBeNull()
    expect(causeIconUrl('')).toBeNull()
  })
})

describe('cause icon sets', () => {
  it('keeps the weapon and gadget sets disjoint', () => {
    // causeIconUrl searches weapons before gadgets. That order is only safe while no name
    // exists in both sets -- otherwise a future scrape could silently start resolving a cause
    // to the wrong image. This is the assertion that licenses the ordering.
    const { WEAPON_ICONS, GADGET_ICONS } = __iconSets
    const overlap = Object.keys(WEAPON_ICONS).filter((k) => k in GADGET_ICONS)
    expect(overlap).toEqual([])
  })

  it('points every alias at a real file', () => {
    const { WEAPON_ICONS, GADGET_ICONS, CAUSE_ALIASES } = __iconSets
    for (const [from, to] of Object.entries(CAUSE_ALIASES)) {
      expect(to in WEAPON_ICONS || to in GADGET_ICONS, `alias ${from} -> ${to}`).toBe(true)
    }
  })

  it('never needs an alias for a name that already resolves', () => {
    // A stale alias would shadow a real file if the scrape later adds that exact name.
    const { WEAPON_ICONS, GADGET_ICONS, CAUSE_ALIASES } = __iconSets
    for (const from of Object.keys(CAUSE_ALIASES)) {
      expect(from in WEAPON_ICONS || from in GADGET_ICONS, `alias key ${from}`).toBe(false)
    }
  })

  it('scraped a plausible number of gadget icons', () => {
    // Guards against a silently-empty glob, which would make every gadget cause render the
    // fallback glyph while the tests above still passed on the weapon cases alone.
    expect(Object.keys(__iconSets.GADGET_ICONS).length).toBeGreaterThan(70)
  })
})
