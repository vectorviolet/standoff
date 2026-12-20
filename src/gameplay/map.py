from __future__ import annotations

import pygame

from pygamine import TiledMap
from util.constants import CORE_SIZE, TILE_WIDTH, TILE_HEIGHT
from gameplay.pathfinding import Outpost, is_wall_object, outpost_of
from gameplay.tiles import Obstacle


class Map(TiledMap):
    """A Tiled .tmx for Standoff: parses base/spawn points + wall obstacles,
    and renders the tile layers (no grid lines, see docs/devlog) into a surface the custom
    Camera blits. Generic tmx loading / pre-render comes from pygamine.TiledMap."""

    camera: object = None  # set by Camera.__init__
    image: pygame.Surface  # built by render()
    rect: pygame.Rect  # built by render()

    def __init__(self, world, tmx_path) -> None:
        super().__init__(tmx_path)
        self.world = world
        self.base_points: dict[int, tuple[float, float]] = {}
        self.spawn_points: dict[int, tuple[float, float]] = {}
        self.get_objects()
        # The shared base and the zombie entrances; None on a map with a base per player.
        self.outpost: Outpost | None = outpost_of(self.tmx)
        self.core_rect: pygame.Rect | None = None
        if self.outpost is not None:
            self.core_rect = pygame.Rect(0, 0, CORE_SIZE, CORE_SIZE)
            self.core_rect.center = (
                round(self.outpost.core[0]),
                round(self.outpost.core[1]),
            )
            # The base is solid for players and zombies (a bullet flies over it).
            Obstacle(
                self.world,
                self.core_rect.topleft,
                self.core_rect.size,
                blocks_bullets=False,
            )

    def get_objects(self) -> None:
        for obj in self.tmx.objects:
            name = obj.name or ""  # Tiled objects may be unnamed
            if "base" in name:
                self.base_points[int(name[-1:])] = (
                    obj.x + TILE_WIDTH / 2,
                    obj.y + TILE_HEIGHT / 2,
                )
            if "spawnPoint" in name:  # matches the Tiled object names (spawnPoint1..N)
                self.spawn_points[int(name[-1:])] = (
                    obj.x + TILE_WIDTH / 2,
                    obj.y + TILE_HEIGHT / 2,
                )
            if is_wall_object(obj):
                Obstacle(self.world, (obj.x, obj.y), (obj.width, obj.height))

    def render(self) -> None:
        image = self.pre_render(alpha=True)
        # The custom Camera blits this whole surface as the full-screen background
        # every frame. convert() (opaque) makes that a plain copy; convert_alpha()
        # would keep the per-pixel alpha channel and force a full-screen *blend*
        # each frame — ~50ms at 1920x1080 on a phone software backbuffer, which
        # was the whole in-game frame budget. The map always fills the viewport
        # (the Camera clamps to map bounds) and there's no per-frame screen clear,
        # so it must be opaque anyway; any untiled cell reads as black (same as
        # the uncleared buffer did before, just stable).
        if pygame.display.get_surface() is not None:
            image = image.convert()
        self.image = image
        self.rect = self.image.get_rect()
