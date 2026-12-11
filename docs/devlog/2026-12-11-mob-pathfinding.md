# Mobs steer around walls
<!-- index | refs: #13, PR #19 | area: Gameplay, network -->

**Date:** 2026-12-11 · **Area:** Gameplay, network · **Issue:** [#13](https://github.com/vectorviolet/standoff/issues/13) · **PR:** [#19](https://github.com/vectorviolet/standoff/pull/19)

## Context

Online, the server moved every mob in a straight line with no wall check, so mobs walked through
walls. Offline, mobs collided with walls but kept pushing into them and got stuck. No screenshots:
the change is movement, not a visual.

## Options

- **A* per mob:** simple, but every mob searches on its own. Rejected for the cost with many mobs.
- **A flow field per target:** one search serves every mob chasing that target. Chosen.
- **Steering only (wall feelers):** cheap, but U-shaped walls still trap mobs. Rejected.

## Decision

A flow field, shared by the server and the offline AI (ADR
[0002](../decisions/0002-mob-pathfinding.md)). The issue asked for one pathfinder for both, with
the choice left to the PR; Claude chose the flow field.

## Result

- Mobs walk around walls to a player or a base, and the server never lets one overlap a wall.
- Targeting, separation, speeds and the network messages are unchanged.
- Cost on level2: about 50 ms once per base, about 5 ms per tile a chased player enters, and
  0.2 to 3 ms per tick to steer 100 to 1600 mobs.
- Along the way, `Entity.move` stopped dropping movement steps under one pixel, which had kept
  slow diagonal movement stuck at wall corners.
