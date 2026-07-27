// Pure chat-turn logic extracted from App.jsx: what to show for a given answer() result, and
// how to build the conversation history sent on the next question. No DOM/React involved, so
// both are directly unit-testable.

export function renderAnswer(result) {
  if (result.error) return result.error
  if ('scores' in result) return result.explanation || 'No explanation available.'
  if ('match_detail' in result) return result.explanation || 'No match details available.'
  if (result.narration) return result.narration
  // Narration is best-effort and can fail -- point at the viz panel (which already renders
  // these same rows as a table/tiles) instead of dumping raw JSON into the chat bubble.
  return result.rows?.length ? 'See the visuals panel for the full breakdown.' : 'No data returned.'
}

export function buildHistory(messages) {
  return messages
    .filter((m) => m.answer !== null)
    .map((m) => ({ question: m.question, answer: m.answer }))
}
