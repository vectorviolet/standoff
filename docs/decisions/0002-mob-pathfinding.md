# 0002. Mobs steer with a shared flow-field pathfinder
<!-- index | refs: #13, PR #19 -->

- **Status:** Accepted
- **Date:** 2026-12-11
- **Issues / PRs:** [#13](https://github.com/vectorviolet/standoff/issues/13), [PR #19](https://github.com/vectorviolet/standoff/pull/19)

## Context

Mobs walked in a straight line at their target. Online, the server stepped them with no wall check,
so they passed through walls. Offline, the local AI collided with walls but got stuck on them. The
server and the offline AI need the same answer to "which way do I go to reach the target around the
walls?", and the server has no display and no tile images.

## Decision

A flow field per target, in `src/gameplay/pathfinding.py` (pure Python, no pygame display):

- `NavGrid`: one cell per map tile, blocked if a wall overlaps it. It also moves a box along walls
  (the server's collision, the same axis-by-axis rule as `gameplay.collision`).
- `Navigator`: the steering direction toward a target, with cached flow fields. 8-way moves that
  never cut a wall corner. A straight walk when a mob-sized box can slide along a clear line within
  six tiles, so mobs do not zigzag in the open.
- Base fields cover the whole map and are never evicted (bases do not move). Fields toward a player
  stop at a path cost of 20 cells (the 5-tile aggro range plus a detour) and only the 32 most
  recent are kept.
- The server reads the walls from the same `.tmx` with pytmx (no images, no display) when a room
  is created. The offline scene builds the grid from the wall Obstacles it already has. Both use
  `is_wall_object` to decide what a wall is.

Targeting rules, separation, speeds and network messages are unchanged: only the direction a mob
walks changes.

## Consequences

- A search runs only when a target is in a goal cell nobody has asked about yet: once per base
  (about 50 ms on the 100x100 level2) and once per tile a chased player enters (about 5 ms).
- The server refuses `!CREATE_ROOM` for a map name that is not a plain, existing, readable map.
- A mob with no known path (off the map, in a wall cell, or a target beyond the field's reach) heads
  straight for the target and wall collision stops it. Fully walled-off targets are not handled
  specially; both shipped maps are fully connected.
- A spawn point inside a wall cell is moved to the nearest open cell.
- `tests/test_pathfinding.py`, `tests/test_game_server.py` and `tests/test_mob.py` check that a mob
  behind a wall reaches the player without overlapping any wall.

## Alternatives considered

- **A* per mob.** Every mob searches on its own, and again whenever its target moves: the most
  expensive choice with hundreds of mobs chasing a few targets.
- **Steering behaviors only (feelers, wall repulsion).** Cheap, but mobs still get trapped in
  U-shaped walls, which is the bug.
