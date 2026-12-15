# The Outpost: a small town with a base to protect
<!-- index | refs: #45, PR #46 | area: Gameplay, network -->

**Date:** 2026-12-15 · **Area:** Gameplay, network · **Issue:** [#45](https://github.com/vectorviolet/standoff/issues/45)

## Context

Until now every player had a base of their own on `level2`, zombies walked to it and did nothing, and there
was no way to lose. The owner decided on one small map with a single base in the middle that the players
protect together, houses to fight around, and a game over when the base falls.

## The map

A 40x40 tile map (64 px tiles), made from the Kenney tiles the game already uses (no new assets). It is
written by `scripts/make_outpost_map.py`, not edited by hand, so the layout can change and be regenerated.

![The whole Outpost: eight houses around a cross of streets, the base in the middle](img/2026-12-15-outpost-map.png)

- The **2x2 base** is in the exact center, on the crossing of the two main streets.
- **Four player spawns** sit on the diagonal corners around the base.
- **Eight houses**, two in every quarter: orange or wooden walls, a plank floor, two doorways each, and a
  dirt path from each doorway to a street.
- **Sixteen zombie entrances** along the edges: the ends of the streets, and two near every corner.
- Crates and bushes are scattered on the grass; they are solid, but never close to a doorway, a street or an
  entrance.

## The base

![A fight at the base: the HP bar at the top, zombies on the street](img/2026-12-15-outpost-match.png)

- **1000 HP**; a zombie touching it takes 10 off once a second. A zombie at the base stands and bites; one
  that has a player close still turns on the player.
- **Spawning** is as before (one zombie every 2 s per living player), but at a random edge entrance.
- The **HP bar** is at the top center; the base has a white outline and a label on the map.
- At 0 HP the match ends for everyone: **BASE DESTROYED**, the time survived and a MAIN MENU button.
  The world stays frozen under the screen.

![The BASE DESTROYED screen with the time survived](img/2026-12-15-outpost-game-over.png)

- **Online the server owns the HP.** It applies every hit, sends `BASE_HP` to the room when the value
  changes (and to a player who joins a running match), and `GAME_OVER` with the time survived at 0. Offline
  the match does the same sums itself. Both messages are shape-checked, fuzzed and listed in
  [ADR 0003](../decisions/0003-network-events-on-the-main-loop.md).
- The numbers (`CORE_MAX_HP`, `CORE_DAMAGE`, `CORE_ATTACK_COOLDOWN`, the spawn rate) are together in
  `src/util/constants.py`.
- A map without a `core` object (`level2`) keeps one base per player, so old maps and tests still work.

## Choices made

- The base is **not solid**: zombies and players can stand on it. Zombies stop at its edge instead.
- The time survived is **counted by the simulation** (the server's ticks, the offline match's frames), so
  pausing an offline match does not count.
- When the base falls, the room's zombies are removed, the room's simulation stops and the room goes back
  to waiting like a fresh one: not started, the base whole again, the guests not ready, and everyone gets
  an `UPDATE_ROOM`. A member who stayed on the room page can ready up and the ruler can start a new match.
  Players on the end screen leave with the MAIN MENU button.
- The base's look is the map's orange rug tiles plus an outline and a "BASE" label drawn by the game: the
  tileset has no building that is 2x2.
- The end screen is built in code like the death screen (`config/panels.yaml` holds the menus, not the
  match's overlays).

## Rejected alternatives

- **A solid base.** Zombies would path to a blocked cell, and the flow field has no goal there.
- **Hand-drawn map in Tiled.** Not reproducible, and the wall tiles depend on their neighbors: the script
  picks the right edge tile for each wall cell.
- **Sending the base from the server in `Room`.** The clients read the base from their own copy of the map,
  so only the HP and the end cross the wire.

## Result

Every entrance has a route to the base (a test walks a zombie from each one), every house can be entered,
and a headless host and guest see the same HP fall and both get `GAME_OVER`.
