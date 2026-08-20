// Whether the invite-code screen must come first: only desktop builds (proxy on) that have no
// stored code. null config (backend unreachable, or dev) never blocks the welcome card.
export function needsInviteCode(appConfig) {
  return Boolean(appConfig && appConfig.proxy && !appConfig.invite_code_set)
}

// Example Data mode: the welcome screen can start the app as GreasyJam without a gamertag or a
// replay folder. GreasyJam's matches ship in the first-run seed, so /api/setup (validation +
// ingestion) is skipped entirely and the rest of the app behaves exactly as if signed in.

export const EXAMPLE_GAMERTAG = 'GreasyJam'

export function makeExampleProfile() {
  return { gamertag: EXAMPLE_GAMERTAG, replayDir: null, example: true }
}

export function isExampleProfile(profile) {
  return Boolean(profile && profile.example === true)
}

// What the welcome form should prefill from a stored profile: never the example identity,
// since a user coming back from example mode should see an empty form, not "GreasyJam".
export function formDefaults(profile) {
  if (!profile || isExampleProfile(profile)) return { gamertag: '', replayDir: '' }
  return { gamertag: profile.gamertag ?? '', replayDir: profile.replayDir ?? '' }
}
