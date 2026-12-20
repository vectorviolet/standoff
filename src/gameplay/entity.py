from __future__ import annotations

import pygame
from typing import Any, cast

from util.constants import (
    ENTITY_LAYER,
    GUI_LAYER,
    HEALTH_BAR_SIZE,
    White,
    Green,
    Yellow,
    Red,
    HIT_RECT_BORDER_COLOR,
)
from gameplay.game_sprite import GameSprite
from gameplay.collision import collide
from pygamine import Debug
from pygamine import load_image
from pygamine import TextObject
from pygamine import Transform

_NAME_FONT = None

# Identical entities (every "zombie", say) ask for the same scaled surface. Cache
# it so they SHARE one source Surface — that keeps the rotation cache in
# GameSprite small (keyed by source identity) instead of per-instance.
_SCALED_IMAGE_CACHE: dict[tuple, pygame.Surface] = {}


def _name_font() -> pygame.font.Font:
    # Lazy: this module is imported before pygame.init() runs in Game.__init__.
    global _NAME_FONT
    if _NAME_FONT is None:
        _NAME_FONT = pygame.font.Font(None, 25)
    return _NAME_FONT


class Entity(GameSprite):
    world: Any  # the GameplayScene; set by Player/Mob subclasses
    hit_rect: pygame.Rect  # set by Player/Mob subclasses
    # Set through setters that __init__ calls (set_name / set_hp / ...).
    name: str
    name_text: TextObject
    health_bar: GameSprite
    hp: int
    max_hp: int
    # Asset keys (config/assets.yaml) of the sounds played when HP drops.
    hurt_sound: str
    death_sound: str

    def __init__(
        self,
        entity_id,
        name,
        name_color,
        position,
        size,
        image_path,
        hp,
        max_hp,
        tint=None,
    ) -> None:
        super().__init__(position=position, layer=ENTITY_LAYER)
        self.id = entity_id

        self.set_name(name, name_color)
        self.set_max_hp(max_hp)
        self.set_hp(hp)
        self.set_entity_image(image_path, position, size, tint)

    @staticmethod
    def scaled_image(image_path, size, tint=None) -> pygame.Surface:
        """The sprite at `image_path` scaled by `size` (and tinted: `tint`, an (r, g, b), is
        multiplied onto it). The result is cached, so a tinted zombie is made once."""
        key = (image_path, round(size, 4), tint)
        surface = _SCALED_IMAGE_CACHE.get(key)
        if surface is None:
            native = cast(pygame.Surface, load_image(image_path))
            w, h = native.get_size()
            surface = pygame.transform.scale(native, (int(w * size), int(h * size)))
            if tint is not None:
                surface.fill((*tint, 255), special_flags=pygame.BLEND_RGBA_MULT)
            _SCALED_IMAGE_CACHE[key] = surface
        return surface

    def set_entity_image(self, image_path, position, size, tint=None) -> None:
        self.set_image(self.scaled_image(image_path, size, tint))
        self.set_position(position)

    def set_name(self, value: str, color) -> None:
        self.name = value
        self.name_text = TextObject(
            Transform((0, 0), (0, 0)), (0, 0), self.name, _name_font(), color
        )

    def __render_health_bar(self) -> None:
        if not hasattr(self, "health_bar"):
            self.health_bar = GameSprite((0, 0), size=HEALTH_BAR_SIZE, layer=GUI_LAYER)

        w, h = HEALTH_BAR_SIZE
        surface = pygame.Surface(HEALTH_BAR_SIZE, pygame.SRCALPHA)
        surface.fill(White)

        if self.hp > self.max_hp * 70 * 0.01:
            color = Green
        elif self.hp > self.max_hp * 35 * 0.01:
            color = Yellow
        else:
            color = Red

        pygame.draw.rect(
            surface, color, pygame.Rect(0, 0, w * self.hp / self.max_hp, h), 0
        )
        pygame.draw.rect(surface, color, pygame.Rect((0, 0), HEALTH_BAR_SIZE), 2)
        self.health_bar.set_image(surface)

    def set_max_hp(self, value) -> None:
        self.max_hp = value
        if hasattr(self, "hp"):
            self.__render_health_bar()

    def set_hp(self, value) -> None:
        # The first call (from __init__) has no old HP to compare with.
        lost_hp = hasattr(self, "hp") and value < self.hp
        was_alive = self.alive
        self.hp = value
        if self.hp <= 0:
            self.kill()
        if hasattr(self, "max_hp"):
            self.__render_health_bar()
        if lost_hp and was_alive and self.hp > 0:
            self.world.play_sfx(self.hurt_sound, self.position)
        elif lost_hp and was_alive:
            self.world.play_sfx(self.death_sound, self.position)

    def lose_hp(self, value) -> None:
        self.set_hp(self.hp - value)

    # rotate() is inherited from GameSprite.

    def move(self, delta) -> None:
        # Only collide against walls in nearby grid cells, not the whole map.
        # Inflate the query by a cell on every side so a wall we move INTO this
        # frame (into an adjacent cell) is still in the candidate set.
        grid = getattr(self.world, "wall_grid", None)
        if grid is not None:
            area = self.hit_rect.inflate(grid.cell_size * 2, grid.cell_size * 2)
            walls = list(grid.query_rect(area))
        else:
            walls = self.world.walls
        # pygame.Rect keeps whole pixels, so adding a sub-pixel step to hit_rect
        # alone drops it (a mob heading mostly sideways would never creep along y).
        # Track the exact position and only take the rect's value on an axis a
        # wall actually pushed back.
        x = self.position.x + delta.x
        self.hit_rect.centerx = int(x)
        pushed = self.hit_rect.centerx
        collide(self, "x", walls)
        if self.hit_rect.centerx != pushed:
            x = self.hit_rect.centerx
        y = self.position.y + delta.y
        self.hit_rect.centery = int(y)
        pushed = self.hit_rect.centery
        collide(self, "y", walls)
        if self.hit_rect.centery != pushed:
            y = self.hit_rect.centery
        self.update_position((x, y))

    def update_position(self, position) -> None:
        self.set_position(position)
        self.hit_rect.center = position

        if self.hp != self.max_hp:
            self.name_text.rect.center = (self.hit_rect.centerx, self.hit_rect.top - 40)
        else:
            self.name_text.rect.center = (self.hit_rect.centerx, self.hit_rect.top - 30)

        self.health_bar.rect.center = (self.hit_rect.centerx, self.hit_rect.top - 20)

    def draw_name(self, surface, camera) -> None:
        camera.draw(surface, self.name_text)

    def draw_rects(self, surface, camera) -> None:
        Debug.draw_rect(surface, camera.apply(self.rect))
        Debug.draw_rect(surface, camera.apply(self.hit_rect), HIT_RECT_BORDER_COLOR)

    def draw_health_bar(self, surface, camera) -> None:
        if self.hp != self.max_hp:
            camera.draw(surface, self.health_bar)
