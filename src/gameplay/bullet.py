from __future__ import annotations

import pygame
from pygame.math import Vector2 as Vec

from util.constants import BULLET_SPEED, BULLET_LAYER, Blue
from gameplay.game_sprite import GameSprite

_BULLET_IMAGE: pygame.Surface | None = None


def _bullet_image() -> pygame.Surface:
    """The one blue dot every bullet shares (made once, so bullets don't churn surfaces)."""
    global _BULLET_IMAGE
    if _BULLET_IMAGE is None:
        _BULLET_IMAGE = pygame.Surface((10, 10), pygame.SRCALPHA)
        pygame.draw.circle(_BULLET_IMAGE, Blue, (5, 5), 5)
    return _BULLET_IMAGE


class Bullet(GameSprite):
    def __init__(self, source, position, angle, range_px: float | None = None) -> None:
        self.world, self.source = source.world, source
        self.movement_speed = BULLET_SPEED
        self.damage = source.bullet_damage  # what the shooter's upgrades make of it
        self.angle = angle
        # How much farther it may fly before it vanishes (None: until it hits something).
        self.range_left = range_px

        super().__init__(position, size=(10, 10), layer=BULLET_LAYER)

        self.set_image(_bullet_image())
        self.set_position(position)

        self.velocity = Vec(1, 0).rotate(-self.angle) * self.movement_speed
        self.rotate(self.angle)

        self.world.bullets.append(self)

    def move(self) -> None:
        step = self.velocity * self.world.delta_time
        self.set_position(self.position + step)
        if self.range_left is not None:
            self.range_left -= step.length()

    def update(self) -> None:
        self.move()
        if self.range_left is not None and self.range_left <= 0:
            self.kill()
            return

        if any(
            wall.blocks_bullets and self.rect.colliderect(wall.rect)
            for wall in self.world.walls
        ):
            self.kill()
            return

        for mob in list(self.world.mobs):
            if mob is not self.source and self.rect.colliderect(mob.rect):
                # The world decides what a hit means: report it to the server
                # online (it owns mob HP), or apply it locally offline.
                self.world.hit_mob(mob, self.damage, self.source)
                self.kill()
                return

        for player in list(self.world.players):
            if player is not self.source and self.rect.colliderect(player.rect):
                player.velocity = Vec(0, 0)
                player.lose_hp(self.damage)
                self.kill()
                return
