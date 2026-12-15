# Runner, tank and boss zombies
<!-- index | refs: #48, PR #PR | area: Gameplay, network -->

**Date:** 2026-12-15 · **Area:** Gameplay, network · **Issues:** [#48](https://github.com/vectorviolet/standoff/issues/48)

## Context

With waves (#47) every zombie was the same, only tougher and faster as the waves went on. The owner
specified three more types and a boss for variety, using the one zombie sprite that exists: a type is a tint,
a size and a few multipliers. The numbers are first guesses for the next play-test (balance is the owner's),
so they live in one table, `ZOMBIE_KINDS` in `src/util/constants.py`, with `BOSS_EVERY_WAVES`.

## What it does

![Wave 5: normal zombies, green runners and dark tanks](img/2026-12-15-zombie-types-mixed.png)

| Type | From wave | Share of a wave | HP | Speed | Hits for | Size | Pays |
|---|---|---|---|---|---|---|---|
| Normal | 1 | the rest | 100% | 100% | 10 | 1x | 5 |
| Runner (green) | 3 | about 20% | 60% | 160% | 5 | 1x | 5 |
| Tank (dark) | 5 | about 10% | 400% | 60% | 25 | 1.4x | 20 |
| Boss (red) | every 10th wave, on top | one | 2000% | 70% | 40 | 1.8x | 100 |

- Every type also gets the wave's own HP (+8% per wave) and speed (+3% per wave, capped at +50%) scaling:
  the boss of wave 10 has 3440 HP.
- "Hits for" is what a zombie takes off a player it touches and off the base once a second.

![A tank next to a normal zombie](img/2026-12-15-zombie-types-tank.png)

- The boss comes first in its wave, and its HP bar sits under the base's bar (same look), with the wave
  title moved below it. It goes away when the boss dies; the killer gets the 100 coins.

![Wave 10: the boss and its bar](img/2026-12-15-zombie-types-boss.png)

- Online the server picks each wave's types, and the new optional `kind` field travels in `SPAWN`, shape-checked,
  fuzzed and in the table of [ADR 0003](../decisions/0003-network-events-on-the-main-loop.md). A server that
  sends no `kind` (0.2.1, or this one before) means a normal zombie. Coins come from the server's own table, so a
  client can't ask for more.

## Choices made

- The mix is a count per wave, not a roll per zombie: `round(share * size)` of the wave's zombies (the wave's
  size is unchanged), shuffled; the boss is extra. Easier to test and to read in the numbers table.
- The boss comes first in its wave, so the bar shows at once.
- A tinted, scaled sprite is made once per type and size and shared (the rotation cache already keys on the
  surface), so there is no per-frame tinting.
- The hit box grows with the size (30 px normal, 42 px tank, 54 px boss), so walls, the pathfinder's line
  of sight and the reach at the base all use the zombie's real size. The flow fields are over 64 px cells, and a
  box up to a cell wide fits through any open cell, so no separate route is needed. A test walks the tank and
  the boss from every entrance of the Outpost to the base.
- "Hits for 5 / 25 / 40" applies to the base too (the base's 10 per bite was the normal one).

## Rejected alternatives

- **A roll per zombie.** The mix of a wave would wander and a test could only check it statistically.
- **New art for the boss.** The owner's spec says existing art only.
- **Sending the size on the wire.** The wire's size is an integer scale; the type already says it.

## Result

A headless host and guest play a wave with every type and a boss (`tests/test_e2e.py`): both see the same type
for every zombie, the boss's bar shows, and the guest's boss kill pays the guest 100 and the host nothing.
