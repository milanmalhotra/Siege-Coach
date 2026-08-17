# 16. The kill feed reports the parser's per-kill cause, not the loadout primary

Date: 2026-08-17

## Status

Accepted

## Context

The match-detail kill feed showed one icon per kill, resolved from the killer's loadout
`primaryWeapon`. That was not a design choice so much as the only thing available: when the feed
was built, r6-rec-parser's `matchFeedback` Kill events carried no per-kill weapon field, so
`_resolve_kill_weapon()` returned the primary and documented itself as the seam for a future
parser that knew better.

r6-rec-parser v0.2.7 added `cause: {name, id}` to every Kill event, naming the weapon, gadget,
unique ability or melee behind it. Measured across all 49 local replay folders (1069 kills):

| kills | share | icon under the old behaviour |
|---|---|---|
| 529 | 49.5% | primary weapon, correct |
| 110 | 10.3% | secondary weapon, wrong gun shown |
| 43 | 4.0% | killer had no loadout, icon blank |
| 22 | 2.1% | gadget / ability / melee, a gun shown instead |

So 16.4% of lines were wrong or missing, and a secondary-weapon kill was indistinguishable from
a primary-weapon one.

The complication is that the parser's coverage is uneven by construction. Cause-id extraction is
100%, but its name table only admits an id on ground truth or an unambiguous corpus derivation,
so 59 distinct ids resolve to `null` and 34.1% of kills have an id with no name. That is not a
gap we can close from this repo.

Icons were a second problem. The vendored weapon SVGs already covered all 31 gun cause-names
seen locally, but nothing in the repo had art for gadgets. `resources/abilities/` existed but is
keyed by operator, and a kill cause arrives as a bare item name with no operator attached.

## Decision

**The kill feed reports the cause, and says when it is guessing.** `_resolve_kill_cause()`
returns `(name, confirmed)`. A named cause is authoritative and wins. An unnamed one falls back
to the killer's primary weapon with `confirmed = false`, and the UI dims that icon and appends
"(weapon not confirmed)" to its label. The API field `killer_weapon` is replaced by `kill_cause`
plus `kill_cause_confirmed`, because the value is now `NITRO CELL` or `MELEE` often enough that
the old name would be a lie.

**Gadgets and unique abilities are one icon namespace, not two.** `db/load_operator_gadgets.py`
scrapes both loadout categories from ubisoft.com into a single `resources/gadgets/`, keyed by
item name. The parser makes no gadget/ability distinction, and 55 of its 95 gadget names are
ability items, so splitting them would invent a boundary the data does not have.

**Cause resolution searches weapons, then gadgets, then melee.** The order is licensed by a test
asserting the two sets are disjoint, verified today at 113 weapon and 90 gadget basenames with
zero overlap. Names that differ between the parser and ubisoft.com go in a small alias table,
admitted only on evidence from real kills.

## Consequences

Coverage on real data goes from 65.9% of kills carrying any cause information to 94.8% carrying
a correct icon. The residual 5.2% is 56 kills with neither a named cause nor a loadout, which
correctly render nothing.

**The accepted downside: a third of kill-feed icons are now explicitly inferred.** We could have
shown nothing for an unnamed cause, which would have been unimpeachable but would have stripped
the icon from a third of the feed. Instead we show a probable answer and mark it. That means the
UI now carries a confidence distinction users must read, and a dimmed icon is a weaker signal
than an absent one. It also means the feed's apparent quality is hostage to an upstream name
table: those 365 kills become correct only when r6-rec-parser names more ids, with no change
here.

Two further costs. The scrape is a build-time dependency on ubisoft.com's public HTML, which can
change shape and would need the regexes revisited; the loader warns loudly rather than failing
silently when a page yields nothing. And `operator_gadgets` deliberately overlaps
`operator_abilities`, so a new operator needs both loaders run to be fully represented.

No backfill was needed. `plan_ingestion()` already re-ingests any folder whose stored
`parser_version` differs from the current one, and matches whose `.rec` has rotated out of the
MatchReplay directory keep null causes and fall back like any unnamed one.
