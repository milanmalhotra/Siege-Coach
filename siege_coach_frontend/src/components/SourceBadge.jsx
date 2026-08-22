// The provenance line for one answer: which population it was drawn from. Inline and always
// visible on purpose, since a tooltip only reaches a player who already suspects the data is
// not what they assumed.
export default function SourceBadge({ source }) {
  if (!source) return null
  return (
    <p className="source-badge">
      <span className="rajdhani source-badge-key">Data</span>
      <span className="source-badge-label">{source.label}</span>
      <span className="source-badge-detail">{source.detail}</span>
    </p>
  )
}
