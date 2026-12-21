"""What build mode (#62) draws over the map: the tile grid, a see-through ghost on every queued
tile with its number, the ghost under the cursor (red where the tile is refused) and a small
progress bar on the tile being built."""

from __future__ import annotations

import pygame

from gameplay.barricade_sprite import crate_image
from gameplay.barricades import Cell
from gameplay.building import BuildSession
from util.constants import White

GRID_COLOR = (255, 255, 255, 55)
GHOST_ALPHA = 150  # a ghost is see-through
CURSOR_ALPHA = 110  # the cursor's even more, so it reads as "not queued yet"
# The silhouette and outline of a ghost on a tile that would be refused.
REFUSED_COLOR = (240, 10, 10)
REFUSED_ALPHA = 190  # mostly opaque, so it reads red on any ground
REFUSED_OUTLINE = 3  # px
BAR_SIZE = (44, 8)
BAR_BACK = (20, 20, 20)
BAR_FILL = (255, 190, 40)


class BuildOverlay:
    def __init__(self, sheet: pygame.Surface, window_size: tuple[int, int]) -> None:
        crate = crate_image(sheet)
        self._ghost = crate.convert_alpha()
        self._ghost.set_alpha(GHOST_ALPHA)
        self._cursor = crate.convert_alpha()
        self._cursor.set_alpha(CURSOR_ALPHA)
        silhouette = pygame.mask.from_surface(crate)
        self._refused = silhouette.to_surface(
            setcolor=(*REFUSED_COLOR, REFUSED_ALPHA), unsetcolor=(0, 0, 0, 0)
        )
        pygame.draw.lines(
            self._refused, REFUSED_COLOR, True, silhouette.outline(), REFUSED_OUTLINE
        )
        self._font = pygame.font.Font(None, max(24, window_size[1] // 24))
        self._grid_layer = pygame.Surface(window_size, pygame.SRCALPHA)
        self._numbers: dict[int, pygame.Surface] = {}

    def draw(
        self,
        window: pygame.Surface,
        camera,
        session: BuildSession,
        tile: int,
        map_cells: Cell,
        cursor: tuple[Cell, bool] | None,
        show_grid: bool = True,
    ) -> None:
        """`map_cells` is the map's size in tiles; `cursor` the tile under the mouse and
        whether it is refused (None: no cursor, as on a phone)."""
        if show_grid:
            self._draw_grid(window, camera, tile, map_cells)
        for number, order in enumerate(session.queue, 1):
            rect = camera.apply(self._tile_rect(order.cell, tile))
            window.blit(self._ghost, rect)
            label = self._number(number)
            window.blit(label, label.get_rect(center=rect.center))
        if cursor is not None:
            cell, refused = cursor
            rect = camera.apply(self._tile_rect(cell, tile))
            window.blit(self._refused if refused else self._cursor, rect)
        first = session.queue.first
        if first is not None and session.progress_ms > 0:
            self._draw_bar(
                window, camera.apply(self._tile_rect(first.cell, tile)), session
            )

    @staticmethod
    def _tile_rect(cell: Cell, tile: int) -> pygame.Rect:
        return pygame.Rect(cell[0] * tile, cell[1] * tile, tile, tile)

    def _number(self, number: int) -> pygame.Surface:
        label = self._numbers.get(number)
        if label is None:
            label = self._numbers[number] = self._font.render(str(number), True, White)
        return label

    def _draw_grid(
        self, window: pygame.Surface, camera, tile: int, map_cells: Cell
    ) -> None:
        """Lines along the edges of the tiles that are on screen."""
        width, height = window.get_size()
        left, top = camera.screen_to_world((0, 0))
        right, bottom = camera.screen_to_world((width, height))
        first_col, last_col = (
            max(0, int(left // tile)),
            min(map_cells[0], int(right // tile) + 1),
        )
        first_row, last_row = (
            max(0, int(top // tile)),
            min(map_cells[1], int(bottom // tile) + 1),
        )
        layer = self._grid_layer
        layer.fill((0, 0, 0, 0))
        y0 = camera.world_to_screen((0, first_row * tile))[1]
        y1 = camera.world_to_screen((0, last_row * tile))[1]
        x0 = camera.world_to_screen((first_col * tile, 0))[0]
        x1 = camera.world_to_screen((last_col * tile, 0))[0]
        for column in range(first_col, last_col + 1):
            x = camera.world_to_screen((column * tile, 0))[0]
            pygame.draw.line(layer, GRID_COLOR, (x, y0), (x, y1))
        for row in range(first_row, last_row + 1):
            y = camera.world_to_screen((0, row * tile))[1]
            pygame.draw.line(layer, GRID_COLOR, (x0, y), (x1, y))
        window.blit(layer, (0, 0))

    @staticmethod
    def _draw_bar(
        window: pygame.Surface, tile_rect: pygame.Rect, session: BuildSession
    ) -> None:
        bar = pygame.Rect((0, 0), BAR_SIZE)
        bar.midbottom = (tile_rect.centerx, tile_rect.top - 4)
        pygame.draw.rect(window, BAR_BACK, bar.inflate(4, 4), border_radius=3)
        fill = bar.copy()
        fill.width = round(bar.width * session.progress)
        pygame.draw.rect(window, BAR_FILL, fill)
