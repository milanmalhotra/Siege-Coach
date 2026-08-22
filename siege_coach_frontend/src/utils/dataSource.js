// Maps an /api/ask result's `source` onto the population the answer was drawn from. The three
// are not comparable: an eight-year-old public season dump, one account's whole live record,
// and whichever local replays happen to be ingested.

const BADGES = {
  sql: {
    label: 'Season 5 ranked, 2017',
    detail: 'Public match dump across many players, not current meta',
  },
  live: {
    label: 'Live account stats',
    detail: 'This player’s whole account, from the r6data API',
  },
  replay_match_history: {
    label: 'Your local replays',
    detail: 'Only the matches ingested from your .rec files',
  },
  replay_coaching_signal: {
    label: 'Your local replays',
    detail: 'Only the matches ingested from your .rec files',
  },
  replay_match_detail: {
    label: 'Your local replays',
    detail: 'One match ingested from your .rec files',
  },
}

// A refusal and a proxy rejection are answers about the app, not about data.
const NO_POPULATION = new Set(['out_of_scope', 'proxy'])

const UNKNOWN = {
  label: 'Source unknown',
  detail: 'This answer did not say which data it came from',
}

export function describeSource(result) {
  if (!result || result.error) return null
  const source = result.source
  // A bare {"error": ...} from /api/ask's own handler has no source at all; so does a
  // request that never reached the backend. Neither has a population to name.
  if (!source || NO_POPULATION.has(source)) return null
  return BADGES[source] || UNKNOWN
}
