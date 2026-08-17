// One "X killed Y" line: killer operator icon, killer name, cause icon, target name,
// target operator icon. Reusable outside the kill-feed list (e.g. a replay-map overlay) --
// it renders only the icon/name sequence, not the clock or any list-item wrapper; callers own
// that context-specific chrome.
//
// causeConfirmed=false means the icon is the killer's primary weapon standing in for a cause
// recparser could not name, so it renders dimmed -- an inferred cause must never look identical
// to a known one.
//
// causeIconColor tints via a mask, not a fill. The vendored weapon SVGs use fill="currentColor",
// which only resolves when the SVG is inlined; loaded via <img src> it renders black regardless
// of theme. Masking also makes the PNG gadget icons tint identically to the SVG weapon ones.
const NO_CAUSE_ICON_GLYPH = '×'

export default function KillLine({
  killer, target,
  killerOperatorIcon, killerOperatorLabel,
  causeIcon, causeLabel, causeIconColor, causeConfirmed = true,
  targetOperatorIcon, targetOperatorLabel,
}) {
  const causeClass = 'kill-line-cause-icon'
    + (causeConfirmed ? '' : ' kill-line-cause-icon-unconfirmed')

  return (
    <span className="kill-line">
      {killerOperatorIcon && (
        <img className="kill-line-op-icon" src={killerOperatorIcon}
             alt={killerOperatorLabel ?? ''} title={killerOperatorLabel} />
      )}
      <span>{killer}</span>
      {causeIcon ? (
        causeIconColor ? (
          <span
            className={`${causeClass} kill-line-cause-icon-tinted`}
            style={{ backgroundColor: causeIconColor,
                     WebkitMaskImage: `url(${causeIcon})`, maskImage: `url(${causeIcon})` }}
            role="img"
            aria-label={causeLabel ?? ''}
            title={causeLabel}
          />
        ) : (
          <img className={causeClass} src={causeIcon}
               alt={causeLabel ?? ''} title={causeLabel} />
        )
      ) : (
        <span className="kill-line-fallback-icon">{NO_CAUSE_ICON_GLYPH}</span>
      )}
      <span>{target}</span>
      {targetOperatorIcon && (
        <img className="kill-line-op-icon" src={targetOperatorIcon}
             alt={targetOperatorLabel ?? ''} title={targetOperatorLabel} />
      )}
    </span>
  )
}
