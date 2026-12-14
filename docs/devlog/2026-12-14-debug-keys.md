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
- F2: the engine outlines the buttons and panels on screen through `Game.panel_manager`: the lobby's
  `PanelManager` in the menus, and in a match the scene's pause panel while paused or its death panel
  once it shows (`GameplayScene.debug_panel_manager()`; `None` while playing). The engine's "Panel" and
  "Under mouse" lines work there too. In a match `Game.draw_debug_borders()` asks
  `GameplayScene.draw_debug_borders()` for the sprites: walls (magenta), zombies and players (their box in
  green, the box they collide with in cyan), bullets (red) and the pause button.
- Both hooks and `panel_manager` read the running match once into a local variable
  (`_match_scene()`): at the time `_on_server_lost` could end it from the network thread at any moment.
  Network events now run on the main loop (see the [network thread entry](2026-12-14-network-thread.md)).
- `GameplayScene.draw()` no longer looks at a debug flag. The engine calls the hooks only while a key is
  on, so nothing is built or drawn otherwise.

![F1 and F2 in the main menu: the panel top right, every button outlined, the one under the mouse yellow with its label](img/debug-keys-menu.png)

![F1 and F2 in a match: the panel top right, walls, players and zombies outlined](img/debug-keys-match.png)

![F1 and F2 on the pause screen: both buttons outlined, the one under the mouse yellow with its label](img/debug-keys-pause.png)

## Rejected alternatives

- Bullets with the sprites' two boxes: a bullet has one box.
- Giving the engine a second panel manager that merges the lobby's and the scene's: the engine reads
  one `panel_manager`, and only one of them is on screen at a time.

## Result

- Differences from before: F11 now shows the engine's window-mode label, like the other games; F1 no
  longer draws the borders; sprite outlines use pygamine's look (the old ones were red, blue and yellow
  2 px rectangles); bullets are outlined now.
- Tests cover each key alone and both together, Esc and close, the panels exposed outside a match only,
  and the borders and lines of the scene.

## Revisit if

- The match gets HUD objects other than the pause button (the touch controls are not outlined yet).
