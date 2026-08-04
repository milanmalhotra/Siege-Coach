// Picks which floor image to show for a given world z. Falls back to the first configured
// floor when z is unknown (no focal player) or when no range matches.
export function selectFloor(floors, z) {
  if (z == null) return floors[0]
  return floors.find((f) => z >= f.minZ && z < f.maxZ) ?? floors[0]
}
