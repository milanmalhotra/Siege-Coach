// Dark is the flagship look; anything unrecognized falls back to it.
export function getInitialTheme(stored) {
  return stored === 'light' ? 'light' : 'dark'
}

export function applyTheme(theme) {
  document.documentElement.dataset.theme = theme
  localStorage.setItem('sc-theme', theme)
}
