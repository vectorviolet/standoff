# A solid base and a zombie attack state
<!-- index | refs: #52, PR #55 | area: Gameplay, network -->

**Date:** 2026-12-15 · **Area:** Gameplay, network · **Issues:** [#52](https://github.com/vectorviolet/standoff/issues/52)

## Context

Play-testing the zombie types (#48) showed two things the owner did not like: a zombie chasing a player walked
straight through the base, and damage on mere contact felt wrong (a zombie "bit" the moment it touched anything).
The owner's spec: the base is a solid block like a wall, and a zombie attacks in an explicit state instead of
hurting on contact. The numbers are first guesses, together in `src/util/constants.py`.

## What it does

- **The base is solid** for players and zombies, online and offline. The pathfinder blocks its cells, so a
  chase past it goes around, and a base flow field now leads to the open cells around the base (a zombie there
  walks straight at the base and ends up flush against its side). Bullets still fly over it.
- **The attack state** (`gameplay/attack.py`): in reach of its target a zombie stops and winds up for 0.4 s
  (0.6 s for tanks and the boss, `windup_ms` in `ZOMBIE_KINDS`) with a small forward lunge, hits once, then waits the
  1 s cooldown before the next wind-up. A player who steps out of reach during the wind-up cancels it and the
  zombie chases again. The same state works on players and on the base (and later on barricades, #49).
- A zombie with a player in range still goes for the player first, and now walks around the base to get there.

![A zombie winding up at the base](img/2026-12-15-attack-state-base.png)

![A zombie lunging at a player](img/2026-12-15-attack-state-player.png)

A chase past the base: the zombie (left) goes around the base to the player instead of through it, and stops
in reach of them (the three frames are the start, under the base and the end):

![A zombie chasing a player behind the base](img/2026-12-15-attack-state-around.png)

- **Online** the server runs the state for every zombie (`GameServer._simulate_mobs`), so the hits on the base
  are timed there, and sends it in the new `MOB_ATTACKS` message after each `UPDATE_MOBS`: a list of
  `(mob id, code)` for the zombies winding up or cooling down. Every client shows the same lunge, and a client
  applies a zombie's hit on its players at the end of the server's wind-up on a player (the split is as before:
  the hit on a player is applied on the clients, the hit on the base on the server). The message is shape-checked,
  fuzzed and in [ADR 0003](../decisions/0003-network-events-on-the-main-loop.md). An older server sends no
  `MOB_ATTACKS`: the client then decides the hits on players itself from its own view, and an older client ignores
  the message.

## Choices made

- A separate `MOB_ATTACKS` message, not a fourth field of the `UPDATE_MOBS` entries: a 0.2.1 client drops a mob
  update that has not exactly three values, so it would have lost all mob movement.
- Reach is `ATTACK_REACH` = 6 px between the zombie's box and its target's box (a player's 35 px hit box, or the
  base). The old contact test used the player's sprite rectangle; now both sides use hit boxes.
- The cooldown starts at the hit and the next wind-up after it, so a zombie hits every 1.4 s (1.6 s for a tank
  or the boss), not every 1 s as before.
- The base is an `Obstacle` that bullets fly over (`blocks_bullets`), so players can still shoot zombies on the
  far side of it. The spec says movement and routes only.
- The lunge moves the sprite only, up to 10 px (times the type's size) forward by the end of the wind-up; the
  boxes and the zombie's position stay put, and a zombie winding up faces its target.
- A zombie at the base keeps pushing against it in its base cell, so crowds along a side spread by the zombies'
  own separation; no extra queueing rule.
- The base's flow field has 12 goals (the open ring around the 2x2 base) and is built the first time it is
  needed, like before.

## Rejected alternatives

- **Pathing to the base's center cell with the base blocked.** Its cell is inside the block, so the field would
  only have reached it from two sides.
- **A fixed client timer per mob for the lunge.** The server's state is the one source, so the screens agree.
- **The server telling clients which player is hit.** More wire for no gain: a client picks the nearest player
  in reach, as the offline zombie does.

## Result

A zombie no longer hurts anything by touching it, the base is an obstacle everyone walks around, and a player can
dodge an attack. Tests: the state machine (wind-up, hit, cooldown, cancel, every type), the base blocking
players and zombies (client and server), zombies reaching a side of the base from every entrance of the Outpost
for every type, a chase past the base, no damage on contact, the messages (checks and fuzz) and a headless host
and guest watching one zombie lunge at the base and read the same base HP (`tests/test_e2e.py`).
