function vertex(cx, cy, r, i, n) {
  const angle = -Math.PI / 2 + (2 * Math.PI * i) / n
  return [cx + r * Math.cos(angle), cy + r * Math.sin(angle)]
}

export function radarPoints(values, cx, cy, r) {
  return values
    .map((v, i) => {
      const [x, y] = vertex(cx, cy, (r * v) / 100, i, values.length)
      return `${x},${y}`
    })
    .join(' ')
}

export function radarRing(n, cx, cy, r) {
  return radarPoints(Array(n).fill(100), cx, cy, r)
}

// Position for an axis label, placed just beyond the 100%-value vertex.
// Returns { x, y, anchor } where anchor is a valid SVG text-anchor value
// chosen from the label's horizontal position relative to the center.
export function labelPos(i, n, cx, cy, r) {
  const [x, y] = vertex(cx, cy, r, i, n)
  const dx = x - cx
  let anchor = 'middle'
  if (dx > 1) anchor = 'start'
  else if (dx < -1) anchor = 'end'
  return { x, y, anchor }
}
