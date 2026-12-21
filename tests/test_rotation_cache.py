"""GameSprite's rotation cache must never hand a surface another (dead) surface's rotation (#60)."""

import pygame

from gameplay import game_sprite
from gameplay.barricade_sprite import crate_image
from gameplay.bullet import _bullet_image
from gameplay.game_sprite import GameSprite


def test_cache_is_keyed_by_the_surface_not_its_id():
    """An id() key outlives its surface and can match a new surface at the same address."""
    surface = pygame.Surface((10, 10), pygame.SRCALPHA)
    sprite = GameSprite(size=(10, 10))
    sprite.set_image(surface)
    sprite.rotate(135)
    assert list(game_sprite._ROTATION_CACHE[surface]) == [135]
    assert all(isinstance(key, pygame.Surface) for key in game_sprite._ROTATION_CACHE)


def test_other_surface_gets_its_own_rotation():
    """A different surface (even one that took over an id) is rotated itself, not served the cache."""
    bullet = pygame.Surface((10, 10), pygame.SRCALPHA)
    boss = pygame.Surface((80, 60), pygame.SRCALPHA)
    a, b = GameSprite(size=(10, 10)), GameSprite(size=(10, 10))
    a.set_image(bullet)
    b.set_image(boss)
    a.rotate(135)
    b.rotate(135)
    assert a.image is not b.image
    assert b.image.get_size() == pygame.transform.rotate(boss, 135).get_size()


def test_bullets_share_one_image():
    assert _bullet_image() is _bullet_image()


def test_crate_cache_is_keyed_by_the_sheet_itself():
    sheet = pygame.Surface((2000, 2000), pygame.SRCALPHA)
    assert crate_image(sheet) is crate_image(sheet)
    assert crate_image(
        pygame.Surface((2000, 2000), pygame.SRCALPHA)
    ) is not crate_image(sheet)
