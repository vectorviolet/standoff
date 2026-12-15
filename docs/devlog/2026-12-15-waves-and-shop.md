# Waves, coins and a shop between waves
<!-- index | refs: #47, #23, PR #50 | area: Gameplay, network -->

**Date:** 2026-12-15 · **Area:** Gameplay, network · **Issues:** [#47](https://github.com/vectorviolet/standoff/issues/47), [#23](https://github.com/vectorviolet/standoff/issues/23)

## Context

After play-testing the Outpost the owner wanted a loop and progress: zombies in waves instead of a steady
trickle, coins for kills, and a shop between waves. The numbers are first guesses for the next play-test, so
they live together in `src/util/constants.py` (`WAVE_*`, `SHOP_*`, `COINS_PER_KILL`, `SHARED_PURSE`).

## What it does

![The HUD: the wave, the coins, the base](img/2026-12-15-waves-hud.png)

- Wave N sends 4 + 3N zombies per player, spread over 30 s; each wave +8% HP and +3% speed (speed capped at +50%).
- The last zombie's death starts a 20 s break: no zombies, "WAVE N CLEARED" and a countdown.

![A break: the SHOP button under the countdown](img/2026-12-15-waves-break.png)

- A kill pays the shooter 5 coins. In a break `B` or the SHOP button opens the shop (the game does not pause);
  `1`-`4` buy, `B`/`Esc` or the break's end closes it.

![The shop after a repair and a damage upgrade](img/2026-12-15-waves-shop.png)

- The run ends only when the base falls; the end screen shows the wave and the time.

![The end screen](img/2026-12-15-waves-game-over.png)

- The best wave is saved per PC (`progress.json`) and shown in the main menu.

![The main menu with the best wave](img/2026-12-15-waves-menu.png)

- Online the server owns waves, coins and purchases: new `WAVE`, `COINS`, `UPGRADES`, `BUY`,
  `PURCHASE_RESULT` messages, all shape-checked, fuzzed and in [ADR 0003](../decisions/0003-network-events-on-the-main-loop.md).

## Choices made

- Scaling is linear: wave N has `1 + step * (N - 1)` of the base HP and speed (wave 1 is plain).
- Price of the n-th purchase = base * (1 + 0.2 * n), counted per player and item (the repair too).
- Damage and fire rate add up (+20% / +15% of the base per purchase), not compound.
- Wave size counts the players in the room when the wave starts.
- Personal coins; `SHARED_PURSE = True` makes one purse per room (tested lightly).
- Only the shooter's client reports a hit, so a kill pays the shooter; before, every client reported every
  bullet (double damage with two players). The server also cuts a reported hit to the shooter's damage.
- `UPGRADES` goes to the whole room, since a player's gun and health are visible to everyone.
- Zombie max HP travels in `SPAWN` (`max_hp`), so health bars are right for tougher waves and late joiners.
- Shop is for living players, and on a map without a shared base (`level2`) it has no repair row.
- Best wave is recorded when a wave is reached, so quitting mid-run keeps it.

## Rejected alternatives

- **Coins as a client value.** A client could set its own coins; the server owns the purse.
- **Compounding scaling.** Hard to reason about with a cap; linear is easy to tune.
- **Sending the damage level in `HIT_MOB`.** The server already knows the purchases.

## Result

A headless host and guest play wave 1 (`tests/test_e2e.py`): both see the same wave, the guest's kills pay the
guest only, a repair raises the one base for both, an upgrade changes only the buyer's gun, a refusal is answered.
