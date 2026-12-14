# Debug borders on F2, the info panel on F1
<!-- index | refs: #35 | area: Tooling -->

**Date:** 2026-12-14 · **Area:** Tooling · **Issue:** [#35](https://github.com/vectorviolet/standoff/issues/35)

## Context

Chokepoint, The Hunted and Logic Games share two debug keys from pygamine (ADR 0014): F1 is the info
panel, F2 outlines things. Standoff had its own version: `Game._handle_core_event` replaced the engine's,
so F2 did nothing, and F1 turned on the info text and, in a match, the borders together.

## Options

- Keep the override and add F2 to it: two copies of the key handling, and F11 would stay without the
  engine's window-mode label.
- Delete the override, let the engine handle Esc, closing the window, F1, F2 and F11, and use its hooks.
  Chosen.

## Decision

- `Game.on_exit_request()` calls `_handle_back()`. The engine calls it for Esc and for the window's close
  button, so both still go back one step (match to menu, menu to the previous menu) instead of quitting.
- F1: the engine's panel, plus `Game.debug_lines()` (mode, mouse, last log line, and in a match the
  players, zombies, bullets and walls). The old top-left text panel is gone, so there is one panel.
- F2: the engine outlines the menus' buttons and panels through `Game.panel_manager`, which is the
  lobby's `PanelManager`, and `None` during a match. In a match `Game.draw_debug_borders()` asks
  `GameplayScene.draw_debug_borders()` for the sprites: walls (magenta), zombies and players (their box in
  green, the box they collide with in cyan) and bullets (red).
- `GameplayScene.draw()` no longer looks at a debug flag. The engine calls the hooks only while a key is
  on, so nothing is built or drawn otherwise.

![F1 and F2 in the main menu: the panel top right, every button outlined, the one under the mouse yellow with its label](img/debug-keys-menu.png)

![F1 and F2 in a match: the panel top right, walls, players and zombies outlined](img/debug-keys-match.png)

## Rejected alternatives

- Bullets with the sprites' two boxes: a bullet has one box.
- Outlining the pause and death panels in a match: they are drawn by the scene, not by the lobby's
  `PanelManager`; the issue asks for the sprites only.

## Result

- Differences from before: F11 now shows the engine's window-mode label, like the other games; F1 no
  longer draws the borders; sprite outlines use pygamine's look (the old ones were red, blue and yellow
  2 px rectangles); bullets are outlined now.
- Tests cover each key alone and both together, Esc and close, the panels exposed outside a match only,
  and the borders and lines of the scene.

## Revisit if

- A match needs outlines for its own UI (pause and death panels).
