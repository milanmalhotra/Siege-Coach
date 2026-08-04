export function toggleHidden(hiddenSet, username) {
  const next = new Set(hiddenSet)
  if (next.has(username)) next.delete(username)
  else next.add(username)
  return next
}
