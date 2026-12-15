from __future__ import annotations

from util.constants import WALL_BORDER_COLOR, WALL_LAYER
from pygamine import Debug
from gameplay.game_sprite import GameSprite


class Obstacle(GameSprite):
    def __init__(self, world, position, size, blocks_bullets=True) -> None:
        self.world = world
        # The shared base is solid to walkers but a bullet flies over it.
        self.blocks_bullets = blocks_bullets
        # Map passes a top-left position; GameSprite is centered, so offset by half-size.
        center = (position[0] + size[0] / 2, position[1] + size[1] / 2)
        super().__init__(center, size=size, layer=WALL_LAYER)
        world.walls.append(self)

    def draw_rect(self, surface) -> None:
        Debug.draw_rect(surface, self.world.camera.apply(self.rect), WALL_BORDER_COLOR)
