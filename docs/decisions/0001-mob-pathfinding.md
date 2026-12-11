# 0001: Mobs steer with a shared flow-field pathfinder

Status: accepted

## Context

Mobs walked in a straight line at their target. Online, the server stepped them
with no wall check, so they passed through walls. Offline, the local AI collided
with walls but got stuck on them. The server and the offline AI need the same
answer to "which way do I go to reach the target around the walls?", and the
server has no display and no tile images.

## Options

- **A* per mob.** Simple, but every mob searches on its own, and again each time
  its target moves. With hundreds of mobs chasing the same few targets that is
  the most expensive choice.
- **Flow field per target (chosen).** One Dijkstra search outward from the target
  cell gives every cell its next step. All mobs chasing that target share it, and
  one mob's steering costs a single dict lookup. Fields are cached by goal cell,
  so a search runs only when a target is in a cell nobody has asked about yet:
  once per base, and once per tile a chased player enters.
- **Steering behaviors only (feelers, wall repulsion).** Cheap, but mobs still
  get trapped in U-shaped walls, which is the bug.

## Decision

`src/gameplay/pathfinding.py`, pure Python with no pygame display:

- `NavGrid`: one cell per map tile, blocked if a wall overlaps it. Also moves a
  box along walls (the server's collision, same axis-by-axis rule as
  `gameplay.collision`).
- `Navigator`: steering direction toward a target, with an LRU cache of flow
  fields. 8-way moves, no cutting wall corners. A clear straight line within six
  tiles is walked directly, so mobs do not zigzag in the open.
- Base fields cover the whole map. Fields toward a player stop at a path cost of
  20 cells, which is enough for the 5-tile aggro range plus a detour and keeps a
  rebuild near 5 ms on the 100x100 map.
- The server reads the walls from the same `.tmx` with pytmx (no images, no
  display) when a room is created. The offline scene builds the grid from the
  wall Obstacles it already has. Both use `is_wall_object` to decide what a wall is.

The targeting rules, separation, speeds and network messages are unchanged: only
the direction a mob walks changes, and the wire format is untouched.

## Consequences

- A mob with no known path (off the map, in a wall cell, or a target beyond the
  field's reach) heads straight for the target and wall collision stops it, as
  before. Fully walled-off targets are not handled specially.
- A spawn point inside a wall cell is moved to the nearest open cell.
- Rebuilding fields on the server thread costs about 5 ms per tile a chased
  player enters; base fields cost about 50 ms once per base.
