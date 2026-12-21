"""Barricades (#49): the rules of the ones standing in a room, with no sockets and no display.

A barricade is a crate on one tile with HP. It blocks players and zombies like a wall does (a
bullet flies over it). The server owns them online and the offline room owns them offline, with
this same class: `Room.place_barricade` is the one way a barricade is placed, and a zombie's hit
on one is `Barricades.damage`. The class keeps its `Navigator` (the zombies' map) in step, so a
placed barricade blocks routes at once and a broken one opens them.

What a place refuses: a tile off the map, the base, a wall, another barricade, a tile with a
player or a zombie in it, or a room that already has BARRICADE_MAX of them (`PlacementRefused`
says which, in `reason`). Nothing changes on a refusal.
"""

from __future__ import annotations

import math
import threading
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

import pygame

from gameplay.pathfinding import Navigator
from util.constants import BARRICADE_HP, BARRICADE_MAX, PLAYER_HIT_RECT

# Why a placement is refused (PLACE_RESULT's reason). "" means placed.
REASON_MAP = "map"
REASON_BASE = "base"
REASON_SPAWN = "spawn"
REASON_WALL = "wall"
REASON_BARRICADE = "barricade"
REASON_LIMIT = "limit"
REASON_PLAYER = "player"
REASON_ZOMBIE = "zombie"
REASON_FAR = "far"  # online: the tile is too far from where the server has the player
# Reasons of the match and the purse, not of the tile (Room.place_barricade, GameServer).
REASON_NONE_CARRIED = "none"
REASON_MATCH = "match"
REASON_DEAD = "dead"
REASONS = (
    REASON_MAP,
    REASON_BASE,
    REASON_SPAWN,
    REASON_WALL,
    REASON_BARRICADE,
    REASON_LIMIT,
    REASON_PLAYER,
    REASON_ZOMBIE,
    REASON_FAR,
    REASON_NONE_CARRIED,
    REASON_MATCH,
    REASON_DEAD,
)

Cell = tuple[int, int]  # (column, row) of a tile


class PlacementRefused(ValueError):
    """A barricade can't go there; `reason` is one of the REASON_* constants."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass
class Barricade:
    id: int
    cell: Cell
    hp: int


def _aim_step(angle: float) -> Cell:
    x = math.cos(math.radians(angle))
    y = -math.sin(math.radians(angle))  # screen y grows downward
    step_x = 0 if abs(x) < math.sin(math.radians(22.5)) else (1 if x > 0 else -1)
    step_y = 0 if abs(y) < math.sin(math.radians(22.5)) else (1 if y > 0 else -1)
    return step_x, step_y


def facing_cell(position: Sequence[float], angle: float, tile: int) -> Cell:
    """The tile a player at `position` faces when aiming at `angle` degrees (counterclockwise
    from the right, as the player's own angle is): the neighbor of the player's tile in that
    direction, one of eight (a diagonal when the aim is about halfway between two)."""
    step_x, step_y = _aim_step(angle)
    return (
        math.floor(position[0] / tile) + step_x,
        math.floor(position[1] / tile) + step_y,
    )


def placement_cell(position: Sequence[float], angle: float, tile: int) -> Cell:
    """The tile a barricade goes on: the one the player faces, or the next one along the aim
    when the player's own box touches it (standing off-center toward it), so the placer is
    never left inside the crate. Client and server both ask this, with the same position."""
    cell = facing_cell(position, angle, tile)
    own = PLAYER_HIT_RECT.copy()
    own.center = (round(position[0]), round(position[1]))
    if not own.colliderect((cell[0] * tile, cell[1] * tile, tile, tile)):
        return cell
    step_x, step_y = _aim_step(angle)
    return cell[0] + step_x, cell[1] + step_y


# How far (in tiles, either way) from the player's own tile the server accepts a previewed tile:
# placement_cell gives a tile one or two steps away, and the server's copy of the position
# lags the client's by a step or so: two steps plus one of lag.
PLACEMENT_REACH = 3


def within_reach(position: Sequence[float], cell: Cell, tile: int) -> bool:
    """Whether a client's previewed `cell` is a tile `placement_cell` could give for a player
    at `position` (the server's copy, which can lag): within PLACEMENT_REACH tiles of the
    player's tile and not that tile itself."""
    own = (math.floor(position[0] / tile), math.floor(position[1] / tile))
    distance = max(abs(cell[0] - own[0]), abs(cell[1] - own[1]))
    return 0 < distance <= PLACEMENT_REACH


class Barricades:
    """The barricades of one room. Thread-safe: online, a player's place arrives on their
    own connection thread while the room's simulation thread hits them."""

    def __init__(
        self,
        max_count: int = BARRICADE_MAX,
        hp: int = BARRICADE_HP,
        keep_routes: bool = True,
    ) -> None:
        """`keep_routes` False makes a read-only view: the bound navigator is only read (its
        map for `refusal`), never blocked or unblocked by the barricades kept here. A client's
        copy of the server's list is one (`mirror`)."""
        self.max_count = max_count
        self.hp = hp
        self._keep_routes = keep_routes
        self.lock = threading.RLock()
        self._items: dict[int, Barricade] = {}
        self._by_cell: dict[Cell, int] = {}
        self._next_id = 0
        self._navigator: Navigator | None = None
        self._spawn_cells: frozenset[Cell] = frozenset()

    def bind(
        self, navigator: Navigator, spawn_points: Iterable[Sequence[float]] = ()
    ) -> None:
        """Use this map for the placement checks and keep its routes in step. Barricades
        left from an earlier map are cleared first. `spawn_points` are the map's player spawn
        points (pixels): no barricade goes on their tiles, or a player who respawns or joins
        there would be trapped inside it."""
        with self.lock:
            self.clear()
            self._navigator = navigator
            self._spawn_cells = frozenset(
                navigator.grid.cell_of((p[0], p[1])) for p in spawn_points
            )

    @property
    def navigator(self) -> Navigator:
        assert self._navigator is not None, "bind the room's map first"
        return self._navigator

    def __len__(self) -> int:
        return len(self._items)

    def get(self, barricade_id: int) -> Barricade | None:
        return self._items.get(barricade_id)

    def at(self, cell: Cell) -> Barricade | None:
        """The barricade standing on `cell`, if any."""
        barricade_id = self._by_cell.get(cell)
        return None if barricade_id is None else self._items[barricade_id]

    def snapshot(self) -> list[tuple[int, int, int, int]]:
        """Every barricade as (id, column, row, hp): the BARRICADES message."""
        with self.lock:
            return [(b.id, b.cell[0], b.cell[1], b.hp) for b in self._items.values()]

    def refusal(
        self,
        cell: Cell,
        players: Iterable[pygame.Rect] = (),
        zombies: Iterable[pygame.Rect] = (),
    ) -> str:
        """Why a barricade can't be placed on `cell`, or "" when it can. `players` and
        `zombies` are the boxes of the living ones: a barricade can't go on top of one."""
        with self.lock:
            navigator = self.navigator
            grid = navigator.grid
            if not grid.in_bounds(*cell):
                return REASON_MAP
            if cell in self._by_cell:
                return REASON_BARRICADE
            if navigator.is_core_cell(cell):
                return REASON_BASE
            if not grid.is_open(*cell):
                return REASON_WALL
            if len(self._items) >= self.max_count:
                return REASON_LIMIT
            if cell in self._spawn_cells:
                return REASON_SPAWN
            tile = pygame.Rect(*self._tile_rect(cell))
            if any(tile.colliderect(box) for box in players):
                return REASON_PLAYER
            if any(tile.colliderect(box) for box in zombies):
                return REASON_ZOMBIE
            return ""

    def place(
        self,
        cell: Cell,
        players: Iterable[pygame.Rect] = (),
        zombies: Iterable[pygame.Rect] = (),
    ) -> Barricade:
        """Place a barricade with full HP on `cell`. Raises PlacementRefused (and changes
        nothing) when `refusal` says no."""
        with self.lock:
            reason = self.refusal(cell, players, zombies)
            if reason:
                raise PlacementRefused(reason)
            return self.add(cell)

    def add(self, cell: Cell, barricade_id: int | None = None) -> Barricade:
        """Put a barricade on a tile `refusal` accepted (the caller holds `lock` from the
        check to here, so nothing can have changed). `barricade_id` keeps a server's id on a
        client's mirror (`mirror`); left out, the next free one is used."""
        with self.lock:
            if self._keep_routes:
                self.navigator.add_barricade(cell)
            if barricade_id is None:
                self._next_id += 1
                barricade_id = self._next_id
            else:
                self._next_id = max(self._next_id, barricade_id)
            barricade = Barricade(barricade_id, cell, self.hp)
            self._items[barricade.id] = barricade
            self._by_cell[cell] = barricade.id
            return barricade

    def mirror(self, entries: Iterable[Sequence[int]]) -> None:
        """A client's copy of the server's barricades, (id, column, row, hp) each and no
        others, so the placement preview can run the same `refusal` the server will. An entry
        that is off the map, on a solid tile, or a repeat of an id or tile is skipped: the
        preview then only misses a refusal, the server stays the one that decides."""
        with self.lock:
            self.clear()
            for barricade_id, column, row, hp in entries:
                cell = (column, row)
                grid = self.navigator.grid
                if (
                    barricade_id in self._items
                    or cell in self._by_cell
                    or not grid.in_bounds(column, row)
                    or not grid.is_open(column, row)
                ):
                    continue
                self.add(cell, barricade_id).hp = hp

    def damage(self, barricade_id: int, amount: int) -> bool:
        """A zombie's hit: take `amount` off the barricade's HP. True when it broke, and it is
        removed (its tile is open again). False for a barricade already gone (a second zombie
        hit it in the same tick) or one that stands."""
        with self.lock:
            barricade = self._items.get(barricade_id)
            if barricade is None:
                return False
            barricade.hp = max(0, barricade.hp - amount)
            if barricade.hp > 0:
                return False
            self.remove(barricade_id)
            return True

    def remove(self, barricade_id: int) -> None:
        with self.lock:
            barricade = self._items.pop(barricade_id)
            del self._by_cell[barricade.cell]
            if self._keep_routes:
                self.navigator.remove_barricade(barricade.cell)

    def clear(self) -> None:
        """A fresh match, or a room reset: no barricades, every tile open again."""
        with self.lock:
            for barricade_id in list(self._items):
                self.remove(barricade_id)
            self._next_id = 0

    def tile_box(self, cell: Cell) -> pygame.Rect:
        """The pixel box of a barricade's tile."""
        return pygame.Rect(*self._tile_rect(cell))

    def _tile_rect(self, cell: Cell) -> tuple[int, int, int, int]:
        tile = self.navigator.grid.tile
        return cell[0] * tile, cell[1] * tile, tile, tile
