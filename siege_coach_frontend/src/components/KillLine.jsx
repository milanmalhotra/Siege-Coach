// One "X killed Y" line: killer operator icon, killer name, weapon icon, target name,
// target operator icon. Reusable outside the kill-feed list (e.g. a replay-map overlay) --
// it renders only the icon/name sequence, not the clock or any list-item wrapper; callers own
// that context-specific chrome.
//
// weaponIconColor is a CSS color value applied to the weapon icon via a mask, not a fill --
// the vendored weapon SVGs use fill="currentColor", which only resolves through the page's
// CSS `color` when the SVG is inlined in the DOM. Loaded via <img src>, currentColor falls
// back to black regardless of page theme, which is illegible on a dark background. Masking
// lets each caller choose (or omit) a tint independently -- e.g. the kill feed always wants
// the accent orange, but a future replay-map overlay may not.
const NO_WEAPON_ICON_GLYPH = '×'

export default function KillLine({
  killer, target,
  killerOperatorIcon, killerOperatorLabel,
  weaponIcon, weaponLabel, weaponIconColor,
  targetOperatorIcon, targetOperatorLabel,
}) {
  return (
    <span className="kill-line">
      {killerOperatorIcon && (
        <img className="kill-line-op-icon" src={killerOperatorIcon}
             alt={killerOperatorLabel ?? ''} title={killerOperatorLabel} />
      )}
      <span>{killer}</span>
      {weaponIcon ? (
        weaponIconColor ? (
          <span
            className="kill-line-weapon-icon kill-line-weapon-icon-tinted"
            style={{ backgroundColor: weaponIconColor,
                     WebkitMaskImage: `url(${weaponIcon})`, maskImage: `url(${weaponIcon})` }}
            role="img"
            aria-label={weaponLabel ?? ''}
            title={weaponLabel}
          />
        ) : (
          <img className="kill-line-weapon-icon" src={weaponIcon}
               alt={weaponLabel ?? ''} title={weaponLabel} />
        )
      ) : (
        <span className="kill-line-fallback-icon">{NO_WEAPON_ICON_GLYPH}</span>
      )}
      <span>{target}</span>
      {targetOperatorIcon && (
        <img className="kill-line-op-icon" src={targetOperatorIcon}
             alt={targetOperatorLabel ?? ''} title={targetOperatorLabel} />
      )}
    </span>
  )
}
