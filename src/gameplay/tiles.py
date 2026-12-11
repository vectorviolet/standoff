from __future__ import annotations

import pygame

from util.constants import WALL_LAYER, Yellow
from gameplay.game_sprite import GameSprite


class Obstacle(GameSprite):
    def __init__(self, world, position, size) -> None:
        self.world = world
        # Map passes a top-left position; GameSprite is centered, so offset by half-size.
        center = (position[0] + size[0] / 2, position[1] + size[1] / 2)
        super().__init__(center, size=size, layer=WALL_LAYER)
        world.walls.append(self)

    def draw_rect(self, surface) -> None:
        pygame.draw.rect(surface, Yellow, self.world.camera.apply(self.rect), 2)
