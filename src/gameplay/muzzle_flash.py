import pygame
from util.constants import EFFECT_LAYER, FLASH_DURATOION
from gameplay.game_sprite import GameSprite
from random import randint, choice


class MuzzleFlash(GameSprite):
    def __init__(self, world, position, angle) -> None:
        self.world = world
        self.spawn_time = pygame.time.get_ticks()
        side = randint(20, 50)
        size = side, side

        super().__init__(
            position,
            size=size,
            image_path=choice(world.gun_flashes),
            layer=EFFECT_LAYER,
        )
        self.set_position(position)
        self.rotate(angle)

        world.effects.append(self)

    def update(self) -> None:
        if pygame.time.get_ticks() - self.spawn_time > FLASH_DURATOION:
            self.kill()
