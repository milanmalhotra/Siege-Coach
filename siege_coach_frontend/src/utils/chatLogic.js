// Pure chat-turn logic extracted from App.jsx: what to show for a given answer() result, and
// how to build the conversation history sent on the next question. No DOM/React involved, so
// both are directly unit-testable.

export function renderAnswer(result) {
  if (result.error) return result.error
  if ('scores' in result) {
    const explanation = result.explanation || 'No explanation available.'
    return result.warning ? `${result.warning}\n\n${explanation}` : explanation
  }
  if ('match_detail' in result) return result.explanation || 'No match details available.'
  // Narration is best-effort and can fail -- point at the viz panel (which already renders
  // these same rows as a table/tiles) instead of dumping raw JSON into the chat bubble.
  const body = result.narration
    || (result.rows?.length ? 'See the visuals panel for the full breakdown.' : 'No data returned.')
  // A warning means data exists despite a recoverable issue (stale cache, a partial-comparison
  // failure) -- surface it alongside the data instead of hiding it (issue #114).
  return result.warning ? `${result.warning}\n\n${body}` : body
}

export function buildHistory(messages) {
  return messages
    .filter((m) => m.answer !== null)
    .map((m) => ({ question: m.question, answer: m.answer }))
}
