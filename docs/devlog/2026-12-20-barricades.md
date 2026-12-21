# Barricades in doorways
<!-- index | refs: #49, PR #58 | area: Gameplay, network -->

**Date:** 2026-12-20 · **Area:** Gameplay, network · **Issues:** [#49](https://github.com/vectorviolet/standoff/issues/49)

> **Update 2026-12-21:** buying, carrying and E placement were replaced by build mode, a grid with a build queue and
> payment when built: see [Build mode](2026-12-21-build-mode.md). This entry describes how it was first made.

## Context

The owner's spec: a shop item (1 barricade for 30 coins) you carry and place with **E** on the tile you face; it
blocks players and zombies, bullets fly over it, it has 300 HP, zombies go around it and attack it only when it
is in their way, and a broken one is removed. Online the server owns them. Owner decisions of 2026-12-20: a zombie
hits a barricade with the attack state of #52 (one hit of its type's damage per wind-up and cooldown, not 10 per
second), E places on the tile where you aim (changed after the first play-test, see "Two presses and a preview"), Android gets a button next to the fire button showing the count
(grayed out at 0), the crate is an existing tile and the HP bar shows only once it is damaged. The numbers
(`BARRICADE_*`, the price in `SHOP_BASE_PRICE`) are first guesses in `src/util/constants.py`.

## What it does

![The shop with the new Barricade row](img/2026-12-20-barricades-shop.png)

![One barricade placed on the tile the player faces, two still carried](img/2026-12-20-barricades-placed.png)

- **Buying and carrying.** "Barricade" is the fifth shop item. It is a *consumable* (`SHOP_CONSUMABLES`): the price
  stays 30 however many you bought, and its slot in a player's purchase counts is how many they carry now (a
  purchase adds one, placing takes one). So no new message tells a client what is carried: it is the fifth count of
  the existing `UPGRADES`.
- **Placing** (`Room.place_barricade`, the same code online and offline): the tile is the neighbor of the player's
  tile in the aim direction (one of eight, snapped to the grid), or the next one along the aim when the placer's own
  box touches that neighbor (so the placer is never left inside the crate). It is refused, with a short note under
  the HUD, on the base, a wall, another barricade, off the map, under another player or a
  zombie, and when the room already has 10. The tile is checked first and the carried barricade is used up only when it is placed.
- **Blocking.** A barricade is an `Obstacle` with `blocks_bullets=False`, like the base, so players and offline
  zombies collide with it and bullets fly over. On the server the same box is a wall in the room's `NavGrid`.
- **Pathfinding.** A barricade blocks its cell for the flow fields, so routes go around it. Fields are cached,
  so placing or breaking one drops every cached field and they are rebuilt, one per goal, when a zombie next
  asks (a base field is about 50 ms, once). Barricades are rare (10 at most), so this stays cheap.
- **Online:** the server owns placing, the cap, HP, removal and the purse. New messages: `PLACE_BARRICADE` (the
  tile the preview showed; the server accepts it near the position it knows), `BARRICADES` (the room's complete
  list of `(id, column, row, hp)`, sent on every change and to a late joiner) and `PLACE_RESULT` (the reason, "" when
  placed). `MOB_ATTACKS` gets code 4, a wind-up on a barricade, and its last field is then the barricade's id, so
  both screens show the lunge facing it. All are shape-checked, fuzzed and in
  [ADR 0003](../decisions/0003-network-events-on-the-main-loop.md).
- **Match end:** `Room.reset_match` clears the barricades; the server then sends an empty `BARRICADES`.
- **Android:** a crate button left of the fire button (the fire button's art, smaller, with the crate and the
  count on it; grayed out at 0). On desktop the HUD shows "Barricades: N  (E: preview, E again: place)" under the coins.

## Two presses and a preview

After the first play-test the owner asked to see the tile before placing. Decision: placing takes two presses.
The first E (or tap on the Android button) shows a half see-through crate on the tile the barricade would go on
(`placement_cell` for the current position and aim, so it moves with the player); the second E (or tap) places it
there. Esc or 3 s without the second press (`BARRICADE_PREVIEW_MS`) cancels it; Esc cancels only the preview, the
next Esc leaves the match as before (`Game._handle_back`, like the shop). The preview turns red when the tile would
be refused; a second press on a red preview shows the same note as before and keeps the preview, so the player can
step aside. No preview when carrying none (the "no barricade" note shows), dead, or with the shop open, and it ends
on death, opening the shop, pausing, the end of the match and when the last carried barricade is gone.

![Left: the preview on a free tile. Right: facing a wall, it is red](img/2026-12-20-barricades-preview.png)

| | Option A: always-on preview while you carry one | Option B (chosen): preview on the first press |
|---|---|---|
| Screen noise | A crate follows you all match | Only when you ask |
| Accidental placing | None (E places) | None (the first press places nothing) |
| Cost | One key press | Two presses |

B was the owner's choice. Online the refusal check runs on the client too: `GameplayScene` keeps a `Barricades`
copy of the server's list (`Barricades.mirror`, rebuilt on every `BARRICADES` message, entries that do not fit the
map are skipped) bound to its own map, and asks the same `refusal` with the boxes of the living
players and zombies it knows. That check only tints the preview: the server decides. Online the second press
always sends `PLACE_BARRICADE` and `PLACE_RESULT` answers (the client's zombies and players lag the server's, so a
red preview must not block the request; offline the room is the truth and a red preview does block it). The copy
is read-only (`Barricades(keep_routes=False)`): it never blocks cells in the client's navigator, which would
rebuild its walls on every `BARRICADES` message and block cells for client-only users such as a mob's open point.

The red preview is the crate's silhouette filled with a strong red plus a 3 px outline (a plain tint read as
dark brown on the dirt).

**What goes over the wire.** The request carries the previewed tile, not the aim angle: the server's copy of a
moving player's position lags, so deriving the tile there could put the crate one tile off the preview. The
server accepts the tile if it is within 3 tiles (Chebyshev) of the player's tile it knows and is not that tile
(else `far`, "Too far away"), then runs the usual refusals; a client cannot place far away.

## "In their way"

The decision that needed thinking. Two options, shown side by side below:

| | Option A: whatever the zombie touches | Option B (chosen): only when it is in the way |
|---|---|---|
| A barricade beside the route | A zombie brushing past it starts breaking it | Ignored: the zombie walks on |
| Open door next to a barricaded one | It breaks the barricade anyway if it touches it | It takes the open door |
| Sealed doorway | It breaks it | It breaks it |
| Barricades as a tool | Pure HP sponge: a zombie wastes time on any of them | A wall that redirects zombies, and a gate that only holds until it breaks |

The spec says zombies "path around them and attack one only when it is in their way", and B is what that says,
so B it is. Concretely (`Navigator.route`): the flow fields treat a barricade as a wall, so a zombie goes around
while any route exists. When none exists (the barricades wall its side in, or the base), a second field is
used, the one *as if the barricades were not there*: the zombie follows it up to the barricade and
`Route.barricade` names the cell it steps into next. That barricade is the one "in its way", and a zombie flush
against it (`ATTACK_REACH_BASE`, like the base) winds up and hits it. The second field is only built when a
zombie has no way around and a barricade exists. For a zombie chasing a player the chase field is capped
(`LOCAL_FIELD_COST`), so its silence proves nothing: there "no way around" is checked on the connected pieces of
the open map (labeled once per change), so a barricade with a long detour is walked around, not attacked. A player in reach, then the base, still come first; if the way
opens (another barricade breaks, or the target moves), the route stops naming the barricade and the wind-up is
canceled.

![Left: a way around exists, the zombie walks around the barricade. Right: it is walled in, so it winds up on the barricade](img/2026-12-20-barricades-in-the-way.png)

A damaged barricade shows its HP bar (the first hit leaves 290 of 300; here it is cut to 140 for the picture):

![A damaged barricade with its HP bar](img/2026-12-20-barricades-damaged.png)

## Choices made

- **Fixed price.** The existing price model (`base * (1 + 0.2 * bought)`) counts purchases, which makes no sense
  for something that is used up, so a consumable always costs its base price (30). The spec asked for a fixed 30.
- **The carried count is a purchase count.** One slot in `UPGRADES`, not a new message. An older client rejects
  a five-count `UPGRADES`; the whole feature is unreleased in 0.3.0, like `MOB_ATTACKS`.
- **Carrying is not capped.** The spec caps barricades in a room (10), not what a player may carry.
- **The tile.** The neighbor of the player's tile in the aim direction, eight directions, never the player's own
  tile; the client sends it and the server accepts it within 3 tiles of its own copy of the position, so a client cannot place far away. A placer
  whose own 35 px box reaches into that tile (off-center toward it, or diagonal near a corner) gets the next tile
  along the aim instead, the same rule on the client and the server (`placement_cell`). Another player's box in
  the chosen tile still refuses it ("a player is in the way").
- **A whole list, not deltas.** `BARRICADES` sends all of them (at most 10 entries), also when one is only hit.
  A lost or reordered message can never leave two screens with different sets.
- **Zombies' damage on a barricade** is the type's damage (normal 10, runner 5, tank 25, boss 40), so a normal
  zombie needs 30 hits, about 42 s, for one barricade; a tank needs 12.
- **Spawn tiles are refused** (new reason `spawn`): every player spawn point of the map. A crate on one would trap
  a player who respawns or joins there, and zombies never clear it. *Changed 2026-12-21 (#62): the refusal is gone,
  because the spawn points sit right beside the base, exactly where players want crates. Instead a player who
  respawns or joins onto a tile that holds a crate is put on the nearest free tile (see
  [Build mode](2026-12-21-build-mode.md)).*
- **Threads.** Online a barricade is placed on a client's connection thread while the room's simulation thread steers
  zombies, so `Navigator.route` and every change of the map (`add_barricade`, `remove_barricade`, `set_core`) share
  one lock: a route never reads a half-cleared cache and a field built before a change can't be stored after it.
- **A barricade beside the base** blocks a ring cell, so a zombie aims for the other cells around the base; a
  fully ringed base is reached through the barricades.
- **An orange crate.** The spec asks for an existing crate tile (tile 128 of the Kenney tiles, cut from
  `spritesheet_tiles.png` at run time, no new file), but the Outpost already has crate decorations of the same
  frame, and at first nothing told them apart. After the play-test the owner picked an orange tint: the crate's
  colors plus (70, 20, 0) (`BARRICADE_TINT`), so it matches the base's orange and keeps its drawing. Multiplying
  by an orange made it dark red-brown, and mixing in orange washed out the detail. The preview and the Android
  button use the same tinted crate.

  ![Placed barricades (orange) next to the map's own crates (brown)](img/2026-12-20-barricades-tint.png)

## Rejected alternatives

- **Zombies attack any barricade they touch** (option A above).
- **Deltas** (`BARRICADE_ADDED`, `BARRICADE_HP`, `BARRICADE_REMOVED`). More messages and more ways to disagree.
- **The client sends the aim angle** and the server derives the tile. It needs no trust, but the server's lagging position puts the crate off the preview, so the previewed tile is sent after all, checked against a reach.
- **A rebuilt pathfinder per change.** Dropping the caches and rebuilding lazily is enough for 10 rare barricades.

## Result

Players can build a doorway shut; zombies go around a barricade when they can and break through when they
can't, one hit per wind-up, and every screen shows the same barricades. Tests (`tests/test_barricades.py`,
`tests/test_e2e.py`): buying and carrying, every placement refusal and the room cap, blocking, the pathfinder
going around and through, a zombie breaking a barricade (offline and on the server) and not attacking one that
is not in its way, a late joiner, the end of a match, the message checks and fuzz, and a headless host and guest
seeing the same barricades and the same lunge.
