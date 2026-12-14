# The map has no grid lines
<!-- index | refs: PR #34 | area: Visual -->

**Date:** 2026-12-14 · **Area:** Visual · **PR:** [#34](https://github.com/vectorviolet/standoff/pull/34)

## Context

`Map.render` drew a gray line over every tile edge (`draw_grid`, 2 px). It dates from the early
prototype, when the lines helped place walls and spawn points. While preparing the README pictures the
lines looked busy next to the other games, and they show through the grass and the roads.

## Options

| With the grid lines | Without |
|---|---|
| ![The map with a gray line on every tile edge](img/2026-12-14-with-grid.png) | ![The same frame without the lines](img/2026-12-14-without-grid.png) |

- **Keep the grid:** unchanged, but every picture carries the lines.
- **Remove it:** the grass and the roads read as one surface; walls and zombies stand out more.
- **Make it a debug option:** more code for a view nobody needs now. A debug border view is planned
  separately (issue #35), which covers that need.

## Decision

Remove the grid, chosen by the owner after comparing the two pictures. `Map.draw_grid` and its
`border_width` argument are gone; the map surface is the tile layers only.

## Rejected alternatives

- A fainter grid: still noise.
- A debug toggle for the grid: see above.

## Result

- The rendered map is exactly the tile layers (`tests/test_map.py`).
- The README preview GIF and gameplay screenshot were retaken without the lines.

Merged in PR #34.

## Revisit if

- Placing walls or spawn points in Tiled needs the grid in the game: use Tiled's own grid, or add the
  debug borders of issue #35.
