export const MAX_CONSECUTIVE_POLL_FAILURES = 5

// Pure decision step for WelcomeCard's ingest-status poll loop: given the previous consecutive
// failure count and this tick's outcome, returns what should happen next -- continue polling,
// finish (backend reported done/error), or bail into an error state -- with no setTimeout, DOM,
// or React involved, so the state machine itself is unit-testable. This is the logic behind the
// bug WelcomeCard.jsx's finishedRef StrictMode comment documents, which shipped with no
// regression coverage until now.
export function nextPollState(prevFailureCount, outcome) {
  if (outcome.type === 'success') {
    if (outcome.status.state === 'done' || outcome.status.state === 'error') {
      return { action: 'finish', failureCount: 0 }
    }
    return { action: 'continue', failureCount: 0 }
  }

  const failureCount = prevFailureCount + 1
  if (failureCount >= MAX_CONSECUTIVE_POLL_FAILURES) {
    return { action: 'error', failureCount }
  }
  return { action: 'continue', failureCount }
}
