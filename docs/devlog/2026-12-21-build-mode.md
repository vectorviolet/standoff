# Build mode with a grid and a build queue
<!-- index | refs: #62 | area: Gameplay, network, UI -->

**Date:** 2026-12-21 · **Area:** Gameplay, network, UI · **Issues:** [#62](https://github.com/vectorviolet/standoff/issues/62)

## Context

Barricades ([#49](2026-12-20-barricades.md)) were bought in the shop, carried, and put down next to the player
with two presses of E. The owner asked for the way base builders do it: show a grid, click the tiles you want, and
the character walks over and builds them one after another. Owner decisions of 2026-12-21: **B** (and an Android
button) toggles build mode; a grid, and a see-through ghost under the cursor that is red where the tile is refused;
left click queues a building, right click takes one out, Esc leaves build mode with the queue kept; the player walks
to each queued tile in order by itself (auto-walk queue, not "stand still and wait"), builds it in about a second,
moving by hand cancels the walk; coins are paid when a building is built. Barricades first; made general so
turrets (#54) can plug in. The look is our own.

## What it does

![Build mode: the grid, four queued tiles with their order numbers and the ghost under the cursor](img/2026-12-21-build-mode-grid.png)

![Building: the player stands beside tile 1 and its progress bar fills; the cursor is on the already queued tile 3, so it shows red](img/2026-12-21-build-mode-progress.png)

![The cursor on the base: red, because a barricade can't go there](img/2026-12-21-build-mode-refused.png)

- **Queue** (`gameplay/building.py`, no pygame display): `BuildQueue` keeps `Order(kind, cell)` in order;
  `BuildSession` is one player's build mode (on or off, the queue, the progress of the order in hand). A building
  is a *kind*: its name is the key of `BUILD_PRICE`, so a turret is one more entry plus one more branch in the
  room's build step. Queueing checks the rules of the tile (`Barricades.refusal`: map, base, wall,
  another barricade) and the room's cap counting what is queued already; a player or zombie standing on a tile is no
  reason to refuse it (it is checked when the tile is built).
- **Walking** (`Approach`): a flow field from every open tile around the queued one, so the walk goes round walls and
  crates and ends on the nearest reachable side. The player's own movement code takes the direction as
  `Player.auto_move`; any input from the controls wins over it and stops the walk (the queue stays). The walk starts
  from the nearest open tile when the player's center is inside a wall tile (flush against it), and gives a tile up
  as unreachable after `BUILD_WALK_MS` (5 s) spent in one tile while walking (entering a new tile restarts the count, so a long walk is never cut off). Online the client's navigator never holds
  the mirrored crates, so the walk uses a grid of the walls plus the mirrored crates, rebuilt only when the set of crate tiles changes (not for HP-only updates). A builder whose center is in a tile a wall only partly covers first steps to the nearest open tile it can reach in a straight line, not through the wall, or is skipped as unreachable at once.
- **Building**: standing beside the tile with its box clear of it, `BUILD_TIME_MS` (1 s) fills a progress bar over
  the tile. Then the scene builds it: offline `Room.place_barricade` checks the tile, charges `BUILD_PRICE` (30) and
  adds the barricade; online it sends `PLACE_BARRICADE` for that one tile and the server does the same, answering
  `PLACE_RESULT` and `COINS`. A tile that has become refused, unaffordable or unreachable is skipped with the usual
  short note; a player or zombie on it is waited for 2 s (`BUILD_WAIT_MS`) first.
- **Esc, B, shop**: Esc (or B again) leaves build mode (the next Esc leaves the match, as for the shop). Owner decision after
  the first review: leaving does *not* pause anything. The queue stays and the character keeps walking and building it
  in the background, gun back in hand; only moving by hand stops the walk, and turning build mode on with B resumes it
  (no key of its own). An open shop holds the walk while it is open.
  Build mode and the shop are one at a time; the gun is off while it is on.
- **Shop**: the Barricade row is gone (rows 1 to 6), `SHOP_CONSUMABLES` and `Economy.use` with it, and `UPGRADES` has
  one count fewer. Because **B** is now build mode, the shop opens with **Tab**.
- **Android**: the crate button beside the fire button is the build button (lit while on, the number of queued tiles
  on it; the fire button is off). In build mode a tap off the buttons and the joystick queues or removes a tile; the
  joystick then answers only around its own base, so a tap is not taken for a stick. The mouse events SDL makes up
  for a touch (`touch=True`: press, motion, release) are ignored for every touch button, or one tap would toggle the
  build button on and off.
- **Spawn tiles are buildable now.** After the first play-test the owner found the tiles beside the base refused as
  "spawn tile": the player spawn points sit right next to it, exactly where players want crates. The `spawn` refusal
  (and `Barricades.bind`'s spawn list) is gone. A player who respawns (`_respawn`) or whose match view gets a crate on
  their tile (a join in a running match; `set_barricades`) is put on the center of the nearest free tile
  (`NavGrid.nearest_open_cell`: a search that steps through open tiles and crates but never through a wall, so it is
  never behind a wall or inside a crate). Offline and online run the same client code: the server only learns
  positions from clients, and it still refuses a tile with a player's box on it. `PLACE_RESULT` loses the reason
  `spawn`; an older server that still sends it shows "Can't place it there".
- **Not changed**: the barricade itself (HP, blocking, zombies attacking one in their way), `BARRICADES`, the cap.
  `facing_cell` and `placement_cell` are gone: nothing derives a tile from the aim any more.

## Options

| | Option A: place next to the player (E, as before) | Option B (chosen): grid, queue, auto-walk |
|---|---|---|
| Picking the tile | the tile you face, one of eight | any tile on screen |
| Several at once | one carried crate per E press | queue them all, the character walks the route |
| Payment | at the shop, carried | when each is built, so a refused tile costs nothing |
| Online | the server derived the tile from a lagging position | one tile per request, a reach check |

Standing still while building (no auto-walk) was the other option for the walk; the owner chose the auto-walk.

## Rejected alternatives

- **Sending the request when the building starts.** The barricade would then appear while the bar is still filling,
  and a player who walks off mid-build would have paid for a crate that is already there. The request goes when the
  building is finished, which is also when the coins are paid.
- **Resume with a key of its own.** Entering build mode already resumes; one key fewer.
- **Pausing the walk when build mode is left** (the first version). The owner wanted the character to keep building while the player shoots.
- **Skipping a tile at once when a zombie stands on it.** A zombie walks on; two seconds of waiting is enough.

## Result

A player can queue a row of crates across a doorway, watch the character build them in order, and be charged only for
what stands. Tests: `tests/test_build_mode.py` (queue, walking round walls, unreachable and refused tiles, waiting,
resume, the scene's keys and clicks, the overlay, the touch taps), `tests/test_barricades.py` (the room's charge and
every refusal, offline and on the server), `tests/test_e2e.py` (a host builds on a headless server and both screens
see it).
