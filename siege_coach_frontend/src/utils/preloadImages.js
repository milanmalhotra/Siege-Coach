// src/preloadImages.js
// Fire-and-forget: kicks off a browser fetch for every URL so it's already cached by the time
// an <img> actually needs it. Called at module-load time by operatorIcons.js/rankIcons.js (both
// small, fixed asset sets) rather than lazily on first render, so icons across the whole app
// stop popping in one at a time as each is first encountered (issue #152 follow-up).
export function preloadImages(urls) {
  // No-ops outside a real browser -- this project's vitest suite runs in plain Node (no
  // jsdom/Testing Library, by design), so `Image` doesn't exist there.
  if (typeof Image === 'undefined') return
  for (const url of urls) {
    if (!url) continue
    const img = new Image()
    img.src = url
  }
}
