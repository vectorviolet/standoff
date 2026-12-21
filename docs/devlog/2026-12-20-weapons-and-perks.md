# Weapons in the shop and a perk per character
<!-- index | refs: #26, PR #59 | area: Gameplay, network -->

**Date:** 2026-12-20 · **Area:** Gameplay, network · **Issues:** [#26](https://github.com/vectorviolet/standoff/issues/26)

## Context

The owner's spec (2026-12-15, approved with the UI behavior on 2026-12-20): two new guns bought once in the shop,
and one perk per character. Everyone starts with the pistol. The machine gun (150 coins) shoots about 2.5x as
fast for 60% damage a bullet, with a slight spread. The shotgun (200 coins) fires 5 pellets in a cone, 50%
damage each, that expire after a short range, and shoots 1.5x slower. The shop's damage and fire-rate upgrades
apply to every gun. Perks: Hitman and Soldier +15% damage, Man Blue and Survivor +15% speed, Robot and Old Man
+30 max HP, Man Brown and Woman Green +15% fire rate. Existing art only: both new guns use each character's
`*_machine.png` pose. The numbers are first guesses in `src/util/constants.py` (`WEAPONS`, `CHARACTER_PERKS`,
`SHOP_BASE_PRICE`).

## What it does

![The three guns firing: pistol, machine gun, shotgun (the pellets are fanned across a cone)](img/2026-12-20-weapons-compare.png)

![The shop with the Machine gun owned and the Shotgun for sale](img/2026-12-20-weapons-shop.png)

![Left: the Hitman page shows "+15% damage". Right: the Robot page shows "+30 max HP"](img/2026-12-20-weapons-perks.png)

- **Weapons** are one table, `WEAPONS`: label, rate and damage as multipliers of the pistol's, pellets per
  shot, spread in degrees, range in pixels (`None`: the bullet flies on) and the character pose that holds it.
  `Player.shoot` fires `pellets` bullets: one stray bullet within the spread, or the pellets fanned evenly across
  the cone with a 2 degree jitter (`PELLET_JITTER`). A pellet carries its range (`Bullet.range_left`) and vanishes
  when it is used up (6 tiles).
- **The shop** has two new rows, Machine gun (150) and Shotgun (200). They are *one-time* items
  (`SHOP_ONE_TIME`): their slot in the purchase counts is 0 or 1, a second purchase is refused with the new
  reason `owned`, and the row then shows "Owned" on a disabled button. Buying a gun equips it at once.
- **Switching.** Keys `1` to `3` pick the pistol, machine gun and shotgun, the mouse wheel cycles through the
  owned guns (unowned ones are skipped, it wraps), and on Android a round button above the fire button (the
  fire button's art, showing the slot number) cycles them. A small label next to the coins names the gun in hand.
- **Lasting.** The gun in hand and the bought guns last the whole match, through death and respawn, like the other
  upgrades. A new match (`Economy.reset`) gives everyone the pistol back.
- **Perks.** `CHARACTER_PERKS` gives each character a `Perk(stat, amount)`. The character page shows its text
  ("+15% damage", `Perk.text`) under the picture. A damage perk adds to the shop's damage multiplier
  (`1 + 0.20 * bought + 0.15`), a fire-rate perk to the shop's fire-rate multiplier, a speed perk scales the
  player's top speed (5 px per frame) and the health perk adds to the max HP (so `PLAYER_MAX_HP + 25 * bought + 30`).
- **Pose.** The pistol keeps today's pose (`char_<name>_gun`), the two new guns use `char_<name>_machine` (new
  keys in `config/assets.yaml`, for files that were already in `assets/`). Other players see your pose.
- **Online** the server owns what is in hand. New messages: `SET_WEAPON` (client to server, the weapon's name;
  the server equips it only when the player owns it) and `WEAPON` (server to client, `(player id, weapon)`, to the
  room after a purchase of a gun or an accepted switch, to the sender alone when a switch was refused, and to a
  late joiner for every player). `HIT_MOB` damage is cut to what the shooter's weapon, upgrades and perk allow
  (`economy.bullet_damage(counts, weapon, character)`), where it was cut to the upgrades alone. `UPGRADES` has two
  more counts (the guns). All are shape-checked, fuzzed and in
  [ADR 0003](../decisions/0003-network-events-on-the-main-loop.md).

## Choices made

- **The number keys do two jobs.** In the shop `1` to `7` buy the row with that number (as `1` to `5` did), and
  with the shop shut `1` to `3` pick a gun. The owner asked for `1` to `3` to switch; the shop's keys already used
  them, but the shop is open only in a break and is a different mode (it also covers the screen), so the two do not
  collide in practice.

  | | Option A: weapon keys always, shop rows by click only | Option B (chosen): one meaning per mode |
  |---|---|---|
  | In a fight | `1` to `3` pick a gun | `1` to `3` pick a gun |
  | With the shop open | Keys never buy | `1` to `7` buy; a gun is picked after closing it |
  | Change | Removes a shop shortcut | None for the shop |
- **Guns are items in `SHOP_ITEMS`, not a new kind of purchase.** Two more counts in the same tuple means `UPGRADES`,
  the price table and the shop rows already carry them. An older client rejects a seven-count `UPGRADES`, the same as
  when the barricade's slot was added; the feature is unreleased in 0.3.0.
- **The weapon is not part of `UPGRADES`.** What is in hand is a choice, not a purchase, so it has its own message,
  and the server can answer a refused switch to the one who asked.
- **A hit is checked against the weapon in hand on the server.** A bullet already in the air when its owner
  switches is judged against the new gun (a pistol bullet from just before a switch to the machine gun is cut to 6);
  the window is a fraction of a second and the cut can only take damage away, so it was kept simple.
- **Rounding.** Damage per bullet is rounded to whole HP after the multipliers (a Hitman's pistol does 12, 11.5
  rounded up). Every client and the server use the same function, so they agree.
- **Pellets are separate hits.** Each pellet reports its own `HIT_MOB` (50% each), so the server needs no new idea
  of a "shot", and a zombie that takes three pellets takes three hits.

## Rejected alternatives

- **A `WEAPON` field inside `UPDATE_PLAYER`.** It would send the weapon with every position update, and a 0.2.1
  peer drops an update of the wrong length.
- **Equipping through `BUY`.** Switching is free and can happen mid-wave, while `BUY` is a break-only purchase.
- **A new sprite for the shotgun.** The spec says existing art only; the machine pose stands for both new guns.

## Result

Every character has one perk, a match can have three guns, and all screens show the gun in hand. Tests
(`tests/test_weapons.py`, plus the existing wave, shop, validation, fuzz and end-to-end tests with the new counts):
the numbers of each gun and perk, one-time purchases and their refusal, equipping only what is owned, the cone
and the range of the shotgun, poses, the keys, the wheel and the touch button, a gun surviving respawn and
resetting with the match, the server cutting a hit to the weapon in hand, and a late joiner being told every gun.
