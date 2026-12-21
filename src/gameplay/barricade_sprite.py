"""A barricade as the match shows and collides with it (#49): a crate on one tile.

It is an `Obstacle` (so players and zombies collide with it like with a wall) that a bullet
flies over, drawn as the crate of Kenney's tiles with a small HP bar once it is damaged. The
rules (HP, placing, breaking) are `gameplay.barricades`; this only shows what they say.
"""

from __future__ import annotations

import weakref

import pygame

from gameplay.tiles import Obstacle
from util.constants import (
    BARRICADE_BAR_SIZE,
    BARRICADE_HP,
    Green,
    Red,
    TILE_HEIGHT,
    TILE_WIDTH,
    Yellow,
)

# The crate's frame in spritesheet_tiles.png (the tileset's 64 px tiles, 10 px apart, 27 per
# row): tile 128 of assets/maps/tileset.tsx.
CRATE_COLUMN, CRATE_ROW = 128 % 27, 128 // 27
SHEET_STRIDE = TILE_WIDTH + 10
# Added to the crate's colors so a placed barricade (and its preview and Android button) reads
# orange, unlike the map's own decorative crates of the same tile.
BARRICADE_TINT = (70, 20, 0)
_CRATE_CACHE: weakref.WeakKeyDictionary[pygame.Surface, pygame.Surface] = (
    weakref.WeakKeyDictionary()  # weak, so a freed sheet's reused id can't match
)


def crate_image(sheet: pygame.Surface) -> pygame.Surface:
    """The crate cut out of the tiles' spritesheet, tinted orange (cut once per sheet)."""
    image = _CRATE_CACHE.get(sheet)
    if image is None:
        frame = (
            CRATE_COLUMN * SHEET_STRIDE,
            CRATE_ROW * SHEET_STRIDE,
            TILE_WIDTH,
            TILE_HEIGHT,
        )
        image = sheet.subsurface(frame).copy()
        image.fill(BARRICADE_TINT, special_flags=pygame.BLEND_RGB_ADD)
        _CRATE_CACHE[sheet] = image
    return image


class BarricadeSprite(Obstacle):
    def __init__(self, world, barricade_id: int, cell, hp: int, sheet) -> None:
        super().__init__(
            world,
            (cell[0] * TILE_WIDTH, cell[1] * TILE_HEIGHT),
            (TILE_WIDTH, TILE_HEIGHT),
            blocks_bullets=False,
        )
        self.barricade_id = barricade_id
        self.cell = tuple(cell)
        self.hp = hp
        self.set_image(crate_image(sheet))

    def draw_health_bar(self, surface, camera) -> None:
        """The small bar over the tile, drawn only once the barricade is damaged."""
        if self.hp >= BARRICADE_HP:
            return
        w, h = BARRICADE_BAR_SIZE
        tile = camera.apply(self.rect)
        bar = pygame.Rect(0, 0, w, h)
        bar.midbottom = (tile.centerx, tile.top - 2)
        ratio = max(0.0, min(1.0, self.hp / BARRICADE_HP))
        pygame.draw.rect(surface, (20, 20, 20), bar.inflate(4, 4))
        color = Green if ratio > 0.5 else Yellow if ratio > 0.25 else Red
        fill = bar.copy()
        fill.width = round(w * ratio)
        pygame.draw.rect(surface, color, fill)
